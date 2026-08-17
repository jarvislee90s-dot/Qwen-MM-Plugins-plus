from __future__ import annotations

import json
import threading

import httpx
import pytest
from qwen_mm_plugins_proxy.config import ProxyConfig, RelayConfig
from qwen_mm_plugins_proxy.pipeline import Pipeline
from qwen_mm_plugins_proxy.server import _upstream_url, run_server


class FakeUpstream:
    """Minimal upstream stub: records last body, answers with a canned completion."""

    def __init__(self):
        self.last_body = None
        self._server = None
        self.port = None

    def start(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("content-length", 0))
                upstream.last_body = json.loads(self.rfile.read(length))
                payload = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *a):
                pass

        upstream = self
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self._server.shutdown()


class NoopVLM:
    def describe(self, image, question=None, tier=1):
        return "fake description"


@pytest.fixture()
def upstream():
    u = FakeUpstream().start()
    yield u
    u.stop()


def test_upstream_url_tolerates_with_and_without_v1():
    for base in ("http://127.0.0.1:9", "http://127.0.0.1:9/v1"):
        url = _upstream_url(RelayConfig(name="u", protocol="chat", base_url=base), "/chat/completions")
        assert url == "http://127.0.0.1:9/v1/chat/completions"


def test_proxy_forwards_text_request_and_transcribes_image(upstream):
    cfg = ProxyConfig(
        bind_port=0,  # ephemeral: avoid colliding with the default 8787 (or another test run)
        relays=[RelayConfig(name="up", protocol="chat", base_url=f"http://127.0.0.1:{upstream.port}/v1")],
        vlm=__import__("qwen_mm_plugins_proxy.config", fromlist=["VLMConfig"]).VLMConfig(model="qwen-vl-max"),
    )
    pipe = Pipeline(
        NoopVLM(), __import__("qwen_mm_plugins_proxy.cache", fromlist=["DescriptionCache"]).DescriptionCache()
    )
    server = run_server(cfg)
    server.pipeline = pipe  # inject NoopVLM pipeline (brief omits this; run_server creates a real VLMClient)
    server_port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        resp = httpx.post(
            f"http://127.0.0.1:{server_port}/v1/chat/completions",
            json={
                "model": "deepseek-v4-pro",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "看图"},
                            {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}},
                        ],
                    }
                ],
            },
        )
        assert resp.status_code == 200
        assert upstream.last_body is not None
        # 上游收到的消息里图片已被替换成描述文字
        texts = json.dumps(upstream.last_body)
        assert "fake description" in texts
        assert "base64,QUJD" not in texts
    finally:
        server.shutdown()
