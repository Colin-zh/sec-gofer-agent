---
tags: [memory, design, rag]
所属模块: src/sec/cognition/retriever.py
---

# 证据检索设计

> 对应源码：`src/sec/cognition/retriever.py`（P3 实现）

## 职责（先看这个）

**Retriever = 并行检索事实记忆 + 聚合证据**：同时检索 [[semantic]]（事实）+ [[episodic]]（事件），返回分层命中及 [[evidence]] 引用。当前不查询 Knowledge，不加载 Procedural 文件。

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
    semantic_memories: tuple[MemoryHit, ...] = ()
    episodic_records: tuple[EpisodicHit, ...] = ()
    refs: tuple[EvidenceRef, ...] = ()

class Retriever:
    def __init__(
        self,
        semantic: SemanticStore,
        episodic: EpisodicStore,
    ): ...
    async def retrieve(self, query: str, top_k: int = 5) -> EvidenceBundle:
        # 并行检索 semantic + episodic
        # 每层 top_k + 分组聚合 + refs 转换
```

## 关键决策

### 决策 1：status 三元（ok/empty/failed），区分「没命中」vs「失败」

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 空列表 | 没命中返回 [] | 简单 | 失败也返回 []，伪装成「没记忆」 |
| B. status 三元（sec-main） | ok/empty/failed | 区分 | 多一个字段 |

**设计目标选择 B**。失败应暴露，但当前实现未完整达到：asyncio.gather(return_exceptions=True) 的异常层被转为空结果；两层均为空时返回 empty，否则 ok，因此 failed 尚未由本检索器产生。loop 可观测到从门面抛出的异常，但无法从当前 bundle 识别被吞掉的单层错误。失败报告需先设计确认再实现。

### 决策 2：并行检索 + 截断

Semantic/Episodic 并行检索，保留未失败层的命中。top_k 分别作用于每层，总命中可达 2 * top_k；没有跨层排序、总 top_k 截断或独立 token 预算。完整请求由 [[context]] 评估窗口压力，不能将其等同于检索器预算截断。

### 决策 3：依赖协议（可插拔），非具体类

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 依赖具体类 | `Retriever(semantic, episodic)` 具体类型 | 简单 | 换后端（SQLite→pgvector）要改 |
| B. 依赖协议 | `Retriever(semantic: SemanticStoreProtocol, ...)` | 可插拔，换后端零改动 | 多定义协议 |

**当前实现采用具体 SemanticStore / EpisodicStore**，可插拔后端由各 store 内部依赖的 VectorStore 协议承担；不额外定义两个 store 协议。[[loop]] 直接复用 Memory / 本模块 Retriever 类型，不另定义同名 Protocol。Memory 包含 gate；直接使用 Retriever 则只做两层检索，不能把两者当成同一门控行为。

### 决策 4：相关性与近期证据的融合（待确认）

**背景**：相关性和近期事件是两种召回语义；混用分数会使排序含义不清，范围过滤必须先于 top-k。

| 方案 | 优点 | 代价 |
| --- | --- | --- |
| 仅相关性召回 | 简单 | 不保证近期经历进入上下文 |
| 相关证据 + 近期事件，来源去重 | 排序语义直观 | 两路数量及预算需确认 |
| RRF/模型重排 | 可融合多种排名 | 增加调参与成本 |

**倾向（待确认）**：保留 query/top_k，范围由宿主明确提供 scope/session/允许节点/time_range/recent_limit。向量检索继续并行；recent_limit > 0 时查询 SQL 最近事件，不由模型扩大权限。相关证据按相似度排序，再追加按时间排序的近期事件，按 session/entry/block/片段去重；具体来源键随索引粒度确认。近期事件不伪造向量分数，最终预算与活跃历史去重归 ContextManager，不预建 RRF 或通用计划。

### 决策 5：部分失败与统一事实来源（待确认）

**背景**：当前单层失败会被转为空；Knowledge 虽可转换引用，但尚未进入统一检索。

传播任一错误能立即暴露故障，却丢弃其他可用证据；分项结果可保留命中，但调用方需检查 partial；异常转 empty 会隐藏故障，不采用。

**倾向（待确认）**：EvidenceBundle 补来源错误，全部成功无命中才 empty，部分失败为 partial，全失败为 failed；取消传播，来源可回查，过滤在召回前执行。Knowledge 作为第三种事实来源进入 refs，不改变 Procedural 路径；接入开关和结果契约需确认，不增加缓存或 EvidenceResolver。

**验证边界**：两路同事件去重、范围过滤、单/全部失败、Knowledge 来源识别和恢复后的实际召回。

## 与行为资源的分工

[[procedural]] 返回 ProceduralSnapshot，经 ContextManager.assemble 的独立参数进入行为上下文。规则加载不走本检索器，也不受 [[gate]] 控制。EvidenceBundle.refs 仅聚合 Semantic/Episodic；KnowledgeHit.to_ref() 虽共享引用结构，但统一知识检索/注入尚未接通。

## 参考分析

| 框架 | 检索 | 借鉴点 |
| --- | --- | --- |
| **sec-main** | MemoryRetriever（并行三层 + 截断 + status） | 并行、截断、status 三元（本 SDK 命名为 Retriever/EvidenceBundle） |

## 相关

- [[semantic]] / [[episodic]]（被检索的层）
- [[gate]]（检索前先门控）
- [[api]]（门面内部组装 retriever）
- [[记忆总览]]（组件导航）
- [[evidence]]（统一引用字段与溯源边界）
- [[procedural]]（独立加载，不是第三路事实检索）
