---
tags: [memory, design, rag]
所属模块: src/sec/memory/retriever.py
---

# 证据检索设计

> 对应源码：`src/sec/memory/retriever.py`（P3 实现）

## 职责（先看这个）

**Retriever = 并行检索多层 + 聚合为证据**：同时检索 [[semantic]]（事实）+ [[episodic]]（事件），截断 + 聚合，返回统一证据分组（`EvidenceBundle`，可兼容记忆与知识）。

```python
retriever = Retriever(semantic, episodic)
result = await retriever.retrieve("客户偏好？", top_k=5)
# → EvidenceBundle(status="ok", semantic_memories=[...], episodic_records=[...])
```

## 核心抽象（重点代码 + 说明）

```python
EvidenceStatus = Literal["ok", "empty", "failed"]

@dataclass(frozen=True)
class EvidenceBundle:
    status: EvidenceStatus   # ok=命中 / empty=没命中 / failed=失败
    semantic_memories: tuple[MemoryEntry, ...] = ()  # 语义记忆证据
    episodic_records: tuple[EpisodicRecord, ...] = ()  # 情景记录证据

class Retriever:
    def __init__(
        self,
        semantic: SemanticStoreProtocol,   # 依赖协议，非具体类（可插拔）
        episodic: EpisodicStoreProtocol,
    ): ...
    async def retrieve(self, query: str, top_k: int = 5) -> EvidenceBundle:
        # 并行检索 semantic + episodic
        # 截断（控制注入 token）+ 聚合
```

## 关键决策

### 决策 1：status 三元（ok/empty/failed），区分「没命中」vs「失败」

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 空列表 | 没命中返回 [] | 简单 | 失败也返回 []，伪装成「没记忆」 |
| B. status 三元（sec-main） | ok/empty/failed | 区分 | 多一个字段 |

**选择 B**。失败要暴露（观测/降级），不能伪装成「没有记忆」。

### 决策 2：并行检索 + 截断

多层（semantic + episodic）并行检索（asyncio.gather），失败互不影响（单层失败降级，不整体失败）；结果按 token 预算截断，控制注入量。

### 决策 3：依赖协议（可插拔），非具体类

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 依赖具体类 | `Retriever(semantic, episodic)` 具体类型 | 简单 | 换后端（SQLite→pgvector）要改 |
| B. 依赖协议 | `Retriever(semantic: SemanticStoreProtocol, ...)` | 可插拔，换后端零改动 | 多定义协议 |

**选择 B**。`Retriever` 依赖 `SemanticStoreProtocol` / `EpisodicStoreProtocol`，换向量库只改 store 实现，retriever 无感。

## 参考分析

| 框架 | 检索 | 借鉴点 |
| --- | --- | --- |
| **sec-main** | MemoryRetriever（并行三层 + 截断 + status） | 并行、截断、status 三元（本 SDK 命名为 Retriever/EvidenceBundle） |

## 相关

- [[semantic]] / [[episodic]]（被检索的层）
- [[gate]]（检索前先门控）
- [[api]]（门面内部组装 retriever）
- [[记忆总览]]（组件导航）
