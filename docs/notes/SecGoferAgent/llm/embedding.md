---
tags: [llm, design, embedding]
所属模块: src/sec/llm/embedding.py
---

# Embedding 模型设计

> 对应源码：`src/sec/llm/embedding.py`（P3 实现）

## 职责（先看这个）

**embedding = 把文本变成「向量」**，与 chat 模型协议独立（文本→向量 vs 消息→消息）。消费方是 RAG（[[long_term]] 的知识写入与检索）。

```python
embeddings = await embedder.embed(["北京天气", "上海天气"])  # → 两个向量
```

## 核心抽象（重点代码 + 说明）

```python
class Embedder(Protocol):
    async def embed(self, texts: Sequence[str]) -> list[Embedding]: ...
    async def aclose(self) -> None: ...

type Embedding = tuple[float, ...]   # 向量
```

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

## 参考分析（开源框架）

| 框架 | 参考点 |
| --- | --- |
| **OpenAI Embeddings API** | /embeddings 端点协议 |
| **sentence-transformers** | 本地向量化 |

## 相关

- [[base]]
- [[long_term]]（RAG 写入/检索）
- [[errors]]
- [[通用Agent SDK架构]]
- [[项目目录结构]]
