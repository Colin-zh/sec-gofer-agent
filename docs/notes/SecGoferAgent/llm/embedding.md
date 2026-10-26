---
tags: [llm, design, embedding]
所属模块: src/sec/llm/embedding.py
---

# Embedding 模型设计

> 对应源码：`src/sec/llm/embedding.py`（**P3 实现**）
> 参考 sec-main `providers/embedding.py`，**仅作思路参考**。

## 职责

定义文本向量化（embedding）的统一协议，与 chat 模型（[[base]] 的 complete/stream）**协议独立**——embedding 输入文本输出向量，chat 输入消息输出消息。

## 为什么独立于 ModelProvider

| 维度 | chat（ModelProvider） | embedding（Embedder） |
| --- | --- | --- |
| 输入 | 消息序列 | 文本序列 |
| 输出 | `AssistantMessage` | 向量 |
| 用途 | 生成 / 推理 | 检索 / 相似度 |
| 消费方 | [[loop]] | [[long_term]]（RAG） |

## 核心抽象

### Embedder 协议

```python
class Embedder(Protocol):
    async def embed(self, texts: Sequence[str]) -> list[Embedding]: ...
    async def aclose(self) -> None: ...
```

### Embedding 类型

```python
type Embedding = tuple[float, ...]   # 向量
```

## 实现：OpenAI 兼容 Embedder

不绑定厂商，指向任意 OpenAI 兼容 `/embeddings` 端点（Ollama、vLLM、本地 embedding 服务）：

```python
class OpenAICompatibleEmbedder:
    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str | None = None,
        timeout: float = 60.0,
        max_input_tokens: int = 512,   # embedding 输入上限远小于 chat
    ) -> None: ...
```

## 用途：RAG 知识向量化

[[long_term]] 长期记忆的两步：

1. **写入**：`embed(知识文本) → 向量 → 存向量库`
2. **检索**：`embed(查询) → 向量 → 相似度检索`

## 设计决策表

| 决策 | 理由 |
| --- | --- |
| 独立 Embedder 协议 | 与 chat 协议不同，混用破坏类型安全 |
| OpenAI 兼容接口 | 覆盖 Ollama / vLLM / 本地，不绑定厂商 |
| `max_input_tokens` | embedding 模型输入上限远小于 chat，需显式限制 |
| 错误用 `EmbedderError` | 与 chat 的 `RetryableProviderError` 区分（[[errors]]） |

## P 阶段

- **P3 实现**（RAG 需要时），P1 / P2 不涉及

## 依赖关系

- 依赖：[[errors]]（EmbedderError）
- 被依赖：[[long_term]]（RAG 写入 / 检索）

## 相关

- [[base]]
- [[long_term]]
- [[errors]]
- [[通用Agent SDK架构]]
- [[项目目录结构]]
