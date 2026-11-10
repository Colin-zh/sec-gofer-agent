---
tags: [llm, design, embedding]
所属模块: src/sec/llm/embedding.py
---

# Embedding 模型设计

> 对应源码：`src/sec/llm/embedding.py`（已实现）

## 职责（先看这个）

**embedding = 把文本变成「向量」**，与 chat 模型协议独立（文本→向量 vs 消息→消息）。消费方是 RAG（[[记忆总览]] 的知识写入与检索）。

```python
embeddings = await embedder.embed(["北京天气", "上海天气"])  # → 两个向量
```

## 核心抽象（重点代码 + 说明）

### 统一配置入口

```python
settings = Settings.from_env()
embedder = OpenAICompatibleEmbedder.from_settings(settings)
```

配置统一由 [[settings]] 读取 EMBEDDING_BASE_URL、EMBEDDING_MODEL、EMBEDDING_API_KEY，超时复用 SEC_TIMEOUT。只有构造客户端时才要求端点和模型非空；无 embedding 配置不影响聊天。密钥不回退聊天服务密钥，本地免鉴权服务可留空。原显式构造方式保留，宿主仍负责 await embedder.aclose()。

### 1. Embedder 协议与 Embedding 类型

```python
class Embedder(Protocol):
    async def embed(self, texts: Sequence[str]) -> list[Embedding]: ...
    async def aclose(self) -> None: ...

type Embedding = tuple[float, ...]   # 向量
```

### 2. OpenAICompatibleEmbedder（实现）

```python
class OpenAICompatibleEmbedder:
    def __init__(self, *, base_url, model, api_key=None,
                 timeout=60.0, max_input_tokens=512): ...
    async def embed(self, texts) -> list[Embedding]: ...  # 失败抛 EmbedderError
```

- `max_input_tokens`：embedding 输入上限远小于 chat，显式限制
- 错误用 `EmbedderError`（与 chat 的 `RetryableProviderError` 区分）

## 关键决策

### 决策 1：独立 Embedder 协议，不并入 ModelProvider

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 并入 ModelProvider | 一个协议管两种 | 协议少 | 输入输出类型完全不同 | 低 |
| B. 独立 Embedder | embed 独立协议 | 类型安全 | 多一个协议 | 高 |

**选择 B**。embed（文本→向量）与 complete（消息→消息）类型不混用。

### 决策 2：OpenAI 兼容接口，不绑定厂商

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 绑定具体厂商 | 各家各写 | 精确 | 多份实现 | 低 |
| B. OpenAI 兼容 | 指向任意 /embeddings 端点 | 覆盖 Ollama/vLLM/本地 | 依赖 OpenAI 协议 | 高 |

**选择 B**。

### 决策 3：错误用 EmbedderError，与 chat 错误区分

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 复用 chat 异常 | RetryableProviderError | 少一个异常 | 语义混淆（embedding 不是 chat） | 低 |
| B. 独立 EmbedderError | 独立异常类型 | 语义清晰 | 多一个异常 | 高 |

**选择 B**。embedding 与 chat 协议独立，错误类型也应独立。

## 参考分析（开源框架）

| 框架 | 参考点 |
| --- | --- |
| **OpenAI Embeddings API** | /embeddings 端点协议 |
| **sentence-transformers** | 本地向量化 |

## 对应实现

> `src/sec/llm/embedding.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 20 | `class Embedder` | 文本向量化协议。 |
| 28 | `class OpenAICompatibleEmbedder` | OpenAI 兼容 /embeddings 端点实现（覆盖 Ollama / vLLM / 本地服务）。 |

## 相关

- [[base]]
- [[记忆总览]]（RAG 写入/检索）
- [[errors]]
- [[模型总览]]
- [[模型总览]]
