---
tags: [retrieval, design, planned]
所属模块: src/sec/retrieval/branch.py（待新增 GraphBranch）
status: planned
---

# 图检索（graph · 规划中）

> **状态：只记录了设计约束与分期，未决定实现。** 具体能力建设待单独讨论。
> 当前实现：`VectorBranch` / `BM25Branch` / `TimeBranch` 三路。

## 为什么记在这里

「图检索」常被当作「再加一路召回」，但接入和实现是两件难度完全不同的事：

| | 接入 | 实现 |
| --- | --- | --- |
| 工作量 | ~20 行 | 取决于「图从哪来」 |
| 风险 | 低（RRF 只看排名） | 图数据质量、多跳扇出、租户隔离 |

## 接入方式（已验证可行，无需改架构）

`Source` Protocol 已经是「可选方法 + 默认返回空」的模式：

```python
class Source(Protocol):
    kind: str
    async def vector_search(...) -> list[SearchHit]: ...          # 必选
    async def keyword_search(...) -> list[SearchHit]: return []   # 可选
    async def time_search(...) -> list[SearchHit]: return []      # 可选

    # 新增（默认不支持）
    async def graph_search(
        self, query: str, top_k: int, filters: SearchFilters, *, hops: int = 1
    ) -> list[SearchHit]:
        return []
```

`GraphBranch` 与 `TimeBranch` 同构：

```python
class GraphBranch:
    def __init__(self, source: Source, *, hops: int = 1):
        self.source, self.hops = source, hops

    async def recall(self, request: SearchRequest) -> list[SearchHit]:
        return await self.source.graph_search(
            request.query, request.candidate_k, request.filters, hops=self.hops
        )
```

`Retriever.hybrid(..., graph_order=True)` 追加一路即可，`RRFFusion` 天然兼容
（只消费 `enumerate(ranking)`，不看分数）。

## 三条硬约束（实现前必须守住）

### 1. 种子在 branch 内部自找，不读其他 branch 的结果

RRF 的假设是**各路并行独立**。若 GraphBranch 需要「先用向量找种子」，
那就在**自己内部**调 `source.vector_search`：

```python
async def graph_search(self, query, top_k, filters, *, hops=1):
    seeds = await self.vector_search(query, seed_k, filters)     # 自找
    return await self.expand_from([s.id for s in seeds], top_k, filters, hops=hops)
```

**代价**：多一次向量相似度计算（embedding 可复用，成本可控）。
「先融合再扩展」的两阶段编排会破坏并行假设，留作后续独立评估。

### 2. memory 与 knowledge **不共用**一张图

| | memory 的图 | knowledge 的图 |
| --- | --- | --- |
| 节点 | `MemoryEntry`（事实） | `KnowledgeChunk`（文档片段） |
| 边 | `same_subject` / `supersedes` | `document_id` 相邻 / （后续）引用 |
| 用途 | 「这个用户还说过什么相关的」 | 「这份文档的上下文是什么」 |

节点和边语义不同，共用一张图会让「相关」的含义变模糊。

### 3. 图是**扩展**，不是**召回**

向量/BM25 能凭 query 直接找到候选；图只能**沿已有关系扩展**。
冷启动（没有种子、没有边）时图召回恒为空。

所以它是「和前三路平级的一路」，但**不能替代向量**——前三路负责找到入口，
图负责从入口走到相关内容。

## score 语义

| 方案 | 公式 | 说明 |
| --- | --- | --- |
| **距离衰减**（倾向） | `1/(1+depth) × Π weight` | 1 跳 0.5、2 跳 0.33 |
| Personalized PageRank | seed 加权 PPR | 更平滑，实现重 |
| 边权重和 | `Σ weight` | 简单，偏袒高连接度节点 |

**必须设 `score_type="graph"`**：进 RRF 后分数会被丢弃，但单路查看时要能判断
「这个 0.5 是什么」——BM25 两种后端方向相反的问题就是反面教材（见
[[storage/keyword_store]] 决策 3）。

## 分期（每期都能独立交付）

| 期 | 内容 | 交付物 |
| --- | --- | --- |
| **1** | 接线：`Source.graph_search` + `GraphBranch` + `hybrid(graph_order=)` | 架构就位，所有实现返回空，行为不变 |
| **2** | 「免费的边」：`Memory` 的 `same_subject` + `supersedes`、`Knowledge` 的 `document_id` 邻接（SQL 直查，不加表） | 可用的一路召回 |
| **3** | `graph_edges` 表 + 写入路径（与向量/BM25 同一事务）+ BFS 多跳 | 可表达自定义关系 |
| **4** | 实体/关系抽取（LLM）→ 异构边 + 边权重 + PPR | 语义图 |

**第 2 期不加表**：`MemoryEntry.subject`、`supersedes`、`KnowledgeChunk.document_id`
/ `locator` 都已经存在，「免费的边」不需要新写入路径。

**第 3 期为什么不做 `graph_nodes` 表**：节点就是业务表的行，复制一份会引入
同步问题（删记忆时图节点残留 = 幽灵节点，见 [[cognition/memory/api]] 的幽灵记忆修复）。

## 未决问题（讨论时先定这些）

| 问题 | 为什么重要 |
| --- | --- |
| `hops` 默认值取 1 还是 2 | 2 跳召回多，但噪声和延迟都涨 |
| 扇出上限（单节点最多扩展几个） | 高连接度节点会爆炸；必须硬限 |
| 边是否跨 `scope` | 多租户下「A 的事实与 B 的事实同 subject」不该连边 |
| 是否要「两阶段编排」（用融合后的 top 当种子） | 种子质量更高，但要改 `Retriever.retrieve` 的编排 |
| 图检索的失败语义 | 图挂了应该降级为「这一路缺席」（`failed_branches`），不影响前三路 |

## 对应实现

> `src/sec/retrieval/branch.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 8 | `class VectorBranch` | 向量召回分支（语义）。 |
| 18 | `class BM25Branch` | 关键词召回分支（BM25），接受跨源共享的 KeywordSource（KeywordIndex）。 |
| 28 | `class TimeBranch` | 时间召回分支（最近优先，底层 SQL ORDER BY updated_at 内联）。 |

## 相关

- [[retrieval/检索总览]]（三路召回现状 + 落地顺序）
- [[retrieval/branch]]（Branch 契约）
- [[retrieval/fusion]]（RRF 只消费排名）
- [[cognition/记忆总览]]（memory / knowledge 的节点与边语义）
- [[storage/存储总览]]（是否需要 `graph_edges` 表）
