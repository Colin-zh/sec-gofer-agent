---
tags: [retrieval, design, rag]
所属模块: src/sec/retrieval/hybrid.py
---

# 混合检索设计

> 对应源码：`src/sec/retrieval/hybrid.py`（后置实现）

## 职责（先看这个）

**Hybrid = 混合检索**：融合向量（语义）+ 关键词（精确）两种检索，取长补短。

```python
hybrid = HybridSearch(vector_store, keyword_search)
hits = await hybrid.search("VIP 客户偏好", top_k=5)   # 语义 + 关键词融合
```

## 核心抽象（待实现，后置）

```python
class HybridSearch:
    def __init__(self, vector: VectorStore, keyword: KeywordSearch): ...
    async def search(self, query, top_k=5) -> list[Hit]:
        # 并行：向量检索 + 关键词检索
        # 融合：RRF（倒数排名融合）或加权
```

## 关键决策（预留）

- **融合方式**：RRF（Reciprocal Rank Fusion，简单稳健）或加权求和
- **场景**：精确关键词（「VIP」）+ 语义（「尊贵会员」）都要命中

## 相关

- [[vector_store]]（向量）
- [[keyword]]（关键词）
- [[reranker]]（混合召回后可精排）
- [[项目目录结构]]
