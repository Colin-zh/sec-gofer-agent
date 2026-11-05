---
tags: [memory, design, rag]
所属模块: src/sec/cognition/episodic.py
---

# 情景记忆设计（Episodic）

> 对应源码：`src/sec/cognition/episodic.py`（P3 实现）

## 职责（先看这个）

**EpisodicStore = 事件索引（Episodic 情景记忆，提炼形态）**：存「发生过什么」（历史事件），供语义检索召回。

> **Episodic 双重身份**：[[session]] 树落盘历史 = Episodic 的「原始形态」（Session 历史 + checkpoint）；本 store = 可检索派生索引。当前 add 接收调用方提供的文本，不自动从消息生成摘要或建索引。

> type 是 episode（[[记忆总览]] 的全局分类）；EpisodicRecord 本身即事件，无需 type 字段。**append-only，无冲突**（事件是已发生的，不会矛盾），只有过期清理。

```python
store = EpisodicStore(create_vector_store(embedder, db, EpisodicRow))
await store.add(
    EpisodicRecord(session_id="s1", entry_id="m1", text="用户问过退款政策", kind="message")
)
hits = await store.search("之前聊过退款吗？", top_k=3, session_id="s1")  # 按会话过滤
```

## 核心抽象（重点代码 + 说明）

```python
EpisodicKind = Literal["message", "tool_call", "tool_result"]

@dataclass(frozen=True)
class EpisodicRecord:  # 输入对象（add 时构造，无 id）
    session_id: str           # 来源会话
    entry_id: str             # 来源树节点（可追溯到 [[session]] 树的原始消息）
    text: str                 # 可检索文本
    kind: EpisodicKind        # message / tool_call / tool_result（事件类型，过滤字段）
    source: str = "user"      # 来源（user/assistant/tool）
    scope: str = "default"    # 作用域
    expires_at: float | None = None  # 过期时间（null=永久）

@dataclass(frozen=True)
class EpisodicHit:  # 输出对象（search 返回，含 id + score）
    id: str
    record: EpisodicRecord
    score: float

class EpisodicStore:
    async def add(self, record: EpisodicRecord) -> str: ...  # 写入（keyword 同步）
    async def vector_search(self, query, top_k, filters) -> list[SearchHit]: ...  # 读（Source 协议）
    async def delete(self, record_id: str) -> None: ...
```

> **读写分离**：`search` 已删除——读检索走 `vector_search`（Source 协议，由 [[api]]（retrieval）的 Retriever 编排）；chunk 分段归并在 Store 层后置。

## 关键决策

### 决策：只索引不复制（原始消息仍存 session 树）

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 复制消息 | episodic 存完整消息副本 | 独立检索 | 重复存储 |
| B. 只建索引（sec-main） | episodic 只存「可检索文本 + entry_id」 | 不重复，可追溯 | 检索后需回查树 |

**选择 B**。`entry_id` 指向 [[session]] 树的原始消息；检索命中后按需回查树取完整内容。

### 来源幂等与自动索引接口

Memory 从完整 turn 的真实节点生成可检索表示，不另调用摘要模型。当前采用每节点一个 message 表示，包含可见文本和工具调用/结果，不包含 system、summary、证据或隐藏推理。scope/session_id/entry_id/kind 为来源唯一键，数据库约束避免重复表示；不同节点相同文本仍是不同经历。不增加块/分片字段，本次不扩展长工具输出分片。

prepare(record) 在事务外准备 embedding，add_prepared(record, embedding, transaction) 在维护事务内写入。索引和 Semantic 结果、turn 成功标记一起提交，不能仅因一个索引存在就认定整个 turn 已整理。

search(query, *, top_k=5, session_id=None, scopes=None) 的用户/会话过滤在底层排名和 top-k 前执行（`scopes` 多值 → `WHERE scope IN (...)`）；同用户的跨会话/分支经历可共享检索，session_id 只用于可选来源定位。公开入口（[[api]] 的 `Memory.retrieve`）强制非空 `scopes`。

### 决策：超长消息分段（待补）

单条消息超过 embedding 模型输入上限时（如 OpenAI 8192 token），不能直接 embed（会失败），也不应截断丢弃。按 token 上限切分片段，保留父级关联：

- `entry_id`（父级关联）+ `chunk_index`（片段顺序）
- 命中片段后可回看同一 entry_id 的相邻片段
- 原消息仍存 session 树，片段只是「索引单位」，不复制原文

> 对齐「分段向量化原则」（见 [[记忆总览]]）：库变大是检索问题，单条变长才是 embedding 问题，正确做法是分段而非截断。

### 决策：相关性与近期经历的召回（待确认）

**背景**：向量相似度回答“相关”，不能代替“最近发生”；时间排序也不能代替相关性。

| 方案 | 优点 | 代价 |
| --- | --- | --- |
| 仅向量 search | 接口少 | 不保证近期经历召回 |
| search + SQL recent | 两种语义明确，近期查询无需 embedding | 需融合去重和时间过滤 |
| 模型生成通用召回计划 | 可解析自然语言策略 | 增加协议和费用 |

**倾向（待确认）**：两个直接入口，由宿主提供范围：

- search：向量相关性，scope/session/允许节点/时间过滤先执行，再 top-k。
- recent：按原始事件时间倒序的 SQL 查询，可在索引未完成时回查原文；返回时间与来源，不伪造向量分数。

Retriever 做基础去重，ContextManager 排除活跃 history 已可见节点；融合方式见 [[api]]。来源删除后的校验/定向清理需确认，不建任务撤销系统。

**验证边界**：自动建索引、重复重试、embedding 失败恢复、过滤前 top-k、时间排序、原文定位、压缩后旧历史回查。

## 相关

- [[vector_store]]（底层）
- [[session]]（原始消息的归属）
- [[记忆总览]]
