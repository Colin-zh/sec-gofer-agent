---
tags: [llm, design, jev]
所属模块: src/sec/llm/jev.py
---

# Jev 兼容结构化决策客户端

## 职责

`JevClient` 调用 Jev 或兼容服务（如 Laya）的 `/v1/systemone`，接收状态和问题，
返回服务原始 JSON（包括 `answers`、`usage` 和可能存在的 `routing`）。
Laya 不是文本生成或 embedding 模型，因此不实现 `ModelProvider` 或 `Embedder`，
也不会自动接入 Agent 的聊天调用。

## 使用

```python
from sec.llm import JevClient

client = JevClient(base_url="http://127.0.0.1:8002")
try:
    result = await client.predict(
        state={"body": "我的订阅被重复扣费，请退款。"},
        questions={
            "department": {
                "type": "choice",
                "instructions": "哪个部门处理？",
                "criteria": {"billing": "付款和退款", "technical": "软件故障"},
            },
        },
    )
    print(result["answers"]["department"]["choice"])
finally:
    await client.aclose()
```

也可使用 `JevClient.from_settings(Settings.from_env())`。`JEV_BASE_URL` 是服务根地址
（可包含反向代理路径，不带 `/v1`），`JEV_API_KEY` 和 `JEV_MODEL` 可选，
超时使用 `SEC_TIMEOUT`。调用官方 Jev 需设置 `JEV_BASE_URL=https://api.typesafe.ai`、
官方 API key 和 `JEV_MODEL=jev-latest`；本地 Laya 可不填 key 和 model，使用自动路由。
`predict(model=...)` 覆盖客户端的默认 model。
容器中的 `127.0.0.1` 指容器自身，应根据服务网络配置正确地址。
`model` 可指定服务支持的检查点；`options` 透传其他请求字段，但不能覆盖三个主要参数。

## 错误与边界

配置缺失或 `options` 覆盖保留字段时抛出 `ValueError`。网络错误、HTTP 错误和
非 JSON 或缺少 `answers` 的响应抛出 `JevError`，原异常保留为 cause；HTTP 错误
包含状态码。调用者负责关闭客户端。本实现不自动重试、不执行模型、不验证预测质量，
不提供 batch 路由；兼容基础决策协议不代表两种服务的模型能力、响应扩展或置信度一致。
详细请求字段和预测置信度请参阅服务方文档。

## 相关

- [[模型总览]]
- [[settings]]
- [[errors]]
