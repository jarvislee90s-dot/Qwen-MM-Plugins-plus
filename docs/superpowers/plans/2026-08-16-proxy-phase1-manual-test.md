# Qwen-MM-Plugins proxy — Phase 1 手工测试用例（人工执行）

> 目的：在真实环境人工验证 Phase 1 一阶段效果（对应 spec §10.5 的 8 项验收）。本文件是可执行的实操步骤，每条都给出**命令 + 预期结果**。真实 harness 直接贴图即可验证；无 harness 时用 curl 直连代理等价模拟。前提：已 `.bash install.sh local` 安装，配好 relay + VLM key。

## 准备

```bash
qwen-mm-plugins-proxy start
qwen-mm-plugins-proxy status
qwen-mm-plugins-proxy check
```

预期：start 后 status 报 running；check 无告警或仅提示。

## T1. Anthropic 入站贴图（等价 Claude Code，§10.5 #1）

```bash
curl -s http://127.0.0.1:8787/v1/messages -H 'content-type: application/json' -d '{
  "model": "deepseek-v4-pro",
  "messages": [{"role": "user", "content": [
    {"type": "text", "text": "这张图里有什么？"},
    {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "<真实png的base64>"}}
  ]}]
}'
```

**预期**：HTTP 200；上游收到图片被替换成 `[图片描述] …`，请求体无 `base64,` 残留；纯文本模型回答正常不报图错。

## T2. Chat 入站 data URL 贴图（Qwen Code，§10.5 #3）

```bash
curl -s http://127.0.0.1:8787/v1/chat/completions -H 'content-type: application/json' -d '{
  "model": "deepseek-v4-pro",
  "messages": [{"role": "user", "content": [
    {"type": "text", "text": "看图"},
    {"type": "image_url", "image_url": {"url": "data:image/png;base64,<占位>"}}
  ]}]
}'
```

**预期**：HTTP 200；上游收到 `[图片描述] …`，无 `base64,` 残留。

## T3. Responses 入站（Codex，§10.5 #2）

```bash
curl -s http://127.0.0.1:8787/v1/responses -H 'content-type: application/json' -d '{
  "model": "deepseek-v4-pro",
  "input": [
    {"role": "user", "content": [{"type": "input_text", "text": "check"}]},
    {"type": "function_call_output", "call_id": "c1", "output": "data:image/png;base64,<占位>"}
  ]
}'
```

**预期**：HTTP 200；字符串内嵌 data URL 被抽出替换为 `[图片]`，无 base64 残留进主模型上下文（§4.2.1 / §5.3）。

## T4. 工具返回图：结构化块 + 字符串 data URL（§10.5 #4）

构造一条 `tool` 消息，`content` 为字符串且内含 `data:image/png;base64,...`。**预期**：字符串 data URL 被抽出替换为 `[图片]`，无 base64 残留。

## T5. vision 模型直通不剥图（§10.5 #7）

```bash
# 同 T2，但 model 换成 qwen-vl-max（内置名单 vision）
```

**预期**：图片原样透传（base64 保留），不注入 `[图片描述]`。

## T6. 未知模型默认拦截（§10.5 #7）

```bash
# 同 T2，但 model 换成 mystery-model
```

**预期**：默认拦截（text_only）→ 走一次 VLM，图片被替换为描述。

## T7. fail-open：拔 VLM key（§10.5 #5）

```bash
# 去除/注释 VLM api_key（QWEN_MM_PROXY_VLM_API_KEY 清空），重启后重跑 T1
```

**预期**：仍返回 HTTP 200（绝不 400/死锁）；图片被剥离 + 注入「看不到图：视觉模型调用失败…」；历史缓存命中项仍注入。

## T8. 多图 [[图片K]] 前缀（§5.6）

同一 user 消息带 2 张图。**预期**：上游收到两条 `[图片描述]`，分别带 `[[图片1]]` / `[[图片2]]`。

## T9. 流式（§10.5 #6）

```bash
curl -N http://127.0.0.1:8787/v1/chat/completions -H 'content-type: application/json' -d '{
  "model": "deepseek-v4-pro", "stream": true,
  "messages": [{"role": "user", "content": "hi"}]
}'
```

**预期**：SSE 流式返回（`data: {...}` 序列 → `[DONE]`）。

## T10. test-image（§8.3）

```bash
qwen-mm-plugins-proxy test-image /path/to/local.png
qwen-mm-plugins-proxy test-image /path/to/local.png --question "红色文字说了什么"
```

**预期**：第一条输出 Tier1（全面）；第二条输出 Tier1 + Tier2（聚焦）对比。

## T11. 生命周期 + 回滚（§10.5 #8）

```bash
qwen-mm-plugins-proxy stop
qwen-mm-plugins-proxy status   # not running
# 卸载 proxy 后校验 ~/.codex/config.toml / ~/.claude/settings.json 用 *.qwen-mm-proxy.bak 还原
```

## T12. relay 按模型路由（spec §6.3，修复 6061b0c）

配两个同 protocol、不同 `models` 的 relay 请求代理。**预期**：按 model fnmatch 命中对应 relay base_url（而非总是第一个）。

---

## 备注 / 已知记录

- 真实 harness 贴图路径 = T1/T2/T3 的 curl 等价；harness 无感知（模型名透传、base64 被代理替换）。
- 上下文预算为 Phase 1 简化版（128k 固定窗口 + bytes/2 粗估，plan 已记录）。
- `check` 双重剥图检测为端口探测占位（plan 已记录）。
