---
tags: [memory, design, rag]
所属模块: src/sec/memory/episodic.py
---

# 情景记忆设计（Episodic）

> 对应源码：`src/sec/memory/episodic.py`（P3 实现）

## 职责（先看这个）

**EpisodicStore = 事件索引（Episodic 情景记忆，提炼形态）**：存「发生过什么」（历史事件），供语义检索召回。

> **Episodic 双重身份**：[[session]] 树落盘历史 = Episodic 的「原始形态」（Session 历史 + checkpoint）；本 store = Episodic 的「提炼形态」（从对话提炼 episode summary，只建向量索引）。

> type 是 episode（[[记忆总览]] 的全局分类）；EpisodicRecord 本身即事件，无需 type 字段。**append-only，无冲突**（事件是已发生的，不会矛盾），只有过期清理。

```python
store = EpisodicStore(vector_store)
await store.add(EpisodicRecord(session_id="s1", entry_id="m1", text="用户问过退款政策", kind="message"))
hits = await store.search("之前聊过退款吗？", top_k=3)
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
    origin: str = "user"      # 来源（user/assistant/tool）
    scope: str = "default"    # 作用域
    expires_at: float | None = None  # 过期时间（null=永久）

@dataclass(frozen=True)
class EpisodicHit:  # 输出对象（search 返回，含 id + score）
    id: str
    record: EpisodicRecord
    score: float

class EpisodicStore:
    async def add(self, record: EpisodicRecord) -> str: ...
    async def search(self, query, *, top_k, session_id=None) -> tuple[EpisodicHit, ...]: ...
```

## 关键决策

### 决策：只索引不复制（原始消息仍存 session 树）

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 复制消息 | episodic 存完整消息副本 | 独立检索 | 重复存储 |
| B. 只建索引（sec-main） | episodic 只存「可检索文本 + entry_id」 | 不重复，可追溯 | 检索后需回查树 |

**选择 B**。`entry_id` 指向 [[session]] 树的原始消息；检索命中后按需回查树取完整内容。

## 相关

- [[vector_store]]（底层）
- [[session]]（原始消息的归属）
- [[记忆总览]]
