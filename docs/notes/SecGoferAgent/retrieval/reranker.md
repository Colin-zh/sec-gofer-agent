---
tags: [retrieval, design, rag]
所属模块: src/sec/retrieval/reranker.py
---

# 重排器设计

> 对应源码：`src/sec/retrieval/reranker.py`（P3 实现 Identity，后置 LLM/Cross-Encoder）

## 职责（先看这个）

**Reranker = 粗召回后的精排**：先粗召回（向量/关键词检索取 top K），再用更精确的模型逐对打分重排。P3 用 Identity（不重排），后置换 LLM/Cross-Encoder。

```python
reranker = LlmReranker(provider)   # 后置
hits = await reranker.rerank(query, top50)   # 精排取 top 5
```

## 核心抽象（重点代码 + 说明）

```python
# Reranker 协议在 [[types]]（4 协议集中）；reranker.py 只留实现
class IdentityReranker:
    """P3：原样返回（不重排）。"""
    async def rerank(self, query: str, result: SearchResult) -> SearchResult:
        return result

class LlmReranker:
    """后置：LLM 逐对打分重排（精确，但慢，只对 top K）。"""

class CrossEncoderReranker:
    """后置：Cross-Encoder 模型打分（比 LLM 快，比向量精确）。"""
```

## 关键决策

### 决策：两阶段检索（粗召回 + 精排），而非一步到位

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 一步向量检索 | 向量 top_k 直接返回 | 简单、快 | 精度有限 |
| B. 两阶段（Reranker） | 粗召回 top K + 精排 top k | 精度高 | 多一次重排 |

**选择 B（后置）**。P3 向量检索够用（Identity）；精度不够时加 Reranker，粗召回 + 精排。

## 对应实现

> `src/sec/retrieval/reranker.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 8 | `class IdentityReranker` | 原样返回（不重排）。 |
| 15 | `class LlmReranker` | 后置：LLM 逐对打分重排（精确，但慢，只对 top K）。 |
| 19 | `class CrossEncoderReranker` | 后置：Cross-Encoder 模型打分（比 LLM 快，比向量精确）。 |

## 相关

- [[vector_store]]（粗召回）
- [[api]]（记忆检索，可选传 reranker）
- [[记忆总览]]
- [[检索总览]]
