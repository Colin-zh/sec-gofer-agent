---
tags: [cognition, memory, design, episodic]
所属模块: src/sec/cognition/memory/episodic.py
status: implemented
---

# 情景记忆（episodic）

> 对应源码：`src/sec/cognition/memory/episodic.py`（140 行）

## 职责

**给 session 树建可检索索引**（CoALA 的 L2 Episodic）。

```
session 树（原始消息，持久）
    │  maintain 时为每个 turn 建索引
    ▼
EpisodicRow（向量 + BM25）+ 指回树节点的 entry_id
```

**关键**：原始消息**仍存 session 树**。`EpisodicStore` 只存「可检索的副本 + 指针」。
删掉索引不影响对话历史。

## 核心类型

```python
EpisodicKind = Literal["message", "tool_call", "tool_result"]

@dataclass(frozen=True, slots=True)
class EpisodicRecord:
    session_id: str
    entry_id: str            # 指回 session 树的节点
    text: str                # 可检索文本
    kind: EpisodicKind
    source: str = "user"     # user / assistant / tool
    scope: str = "default"
    chunk_index: int = 0     # 超长消息分段的片段序号（0 = 未分段）
    expires_at: float | None = None

@dataclass(frozen=True, slots=True)
class EpisodicHit:
    id: str
    record: EpisodicRecord
    score: float
```

## 字段设计

### `entry_id` —— 索引与树的唯一连接

```python
EpisodicRecord(session_id="s1", entry_id="01a1ab...", ...)
```

**用途**：检索命中后，调用方可以 `session.entries[entry_id]` 拿回原始消息
（含完整 tool_call 参数等索引里没存的内容）。

**为什么不复制全文**：树的节点才是真相；索引只是「找到它」的手段。

### `chunk_index` —— 超长消息分段

```python
# 一条 20000 字符的助手回复
_split("...", max_chars=8000)
# → EpisodicRecord(chunk_index=0, text="前 8000 字")
#   EpisodicRecord(chunk_index=1, text="中间 8000 字")
#   EpisodicRecord(chunk_index=2, text="剩余")
```

**为什么分段而非截断**：截断会丢后半段；分段后任意片段可被检索命中。

**`chunk_index=0` 且只有一条** = 未分段。

### `kind` —— 三种消息类型

| kind | 来源 | 是否索引 |
| --- | --- | --- |
| `message` | user / assistant 的文本 | ✅ |
| `tool_call` | 模型发起的工具调用 | ✅（参数可检索） |
| `tool_result` | 工具返回 | ✅（结果可检索） |

**为什么索引工具结果**：用户可能问「上次 grep 找到什么」，需要检索历史工具输出。

### `expires_at` —— 过期

当前**没有自动过期策略**，字段预留。可能的用法：只保留最近 N 天。

## 关键决策

### 决策 1：只建索引，不存原文

| 方案 | 问题 |
| --- | --- |
| A. 索引里存全文 | 数据重复；树改了索引不同步 |
| **B. 存 `entry_id` 指针** | ✅ 单一真相（树）；索引可重建 |

**可重建性**：删掉所有 `EpisodicRow` 后，`maintain()` 重跑能完全恢复——
因为源数据（树）还在。

### 决策 2：`maintain` 时才建索引，不是实时

```
用户对话 → 树（实时落盘）
              ↓ 每 N 个完整 turn（memory_maintenance_threshold）
         maintain() → 建索引 + 提取事实
```

**为什么不在对话中实时索引**：

| 方案 | 问题 |
| --- | --- |
| 实时（每条消息） | embedding 调用会拖慢对话（几十 ms/条） |
| **批量（维护时）** | ✅ 对话快；索引延迟可接受（记忆是「事后回忆」） |

**代价**：刚说的话检索不到。这是「延迟」换「速度」的取舍。

### 决策 3：BFS 之外还要向量检索

`session.history()` 给模型的是**完整路径**（BFS 上下文）；
`EpisodicStore` 给的是**跨会话/跨分支的相似经历**。

| 用途 | 机制 |
| --- | --- |
| 当前对话上下文 | 树（`history()`） |
| 「上次类似问题怎么解决的」 | 向量检索 |

**两者不重叠**：即使索引延迟，当前对话仍然完整。

## 与其他模块的关系

```
MaintenanceTurnResult（maintenance.py）
  ├── indexed=2        ← 本模块建了几条索引
  └── consolidation    ← 语义记忆提取

Memory.retrieve()
  → Retriever → EpisodicStore.vector_search()   ← 本模块实现 Source 协议
```

## 未实现

| 能力 | 状态 |
| --- | --- |
| 过期清理（`expires_at`） | ❌ 字段预留，无策略 |
| 跨会话的「事件序列」推理 | ❌ 只做相似度检索 |
| 实体追踪（谁在何时做了什么） | ❌ 无结构化事件模型 |

## 对应实现

> `src/sec/cognition/memory/episodic.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 18 | `class EpisodicRecord` | 情景记忆（事件记录）。 |
| 32 | `class EpisodicHit` | 检索命中的事件。 |
| 40 | `class EpisodicStore` | 情景记忆存储（只建索引，原始消息仍存 [[session]] 树）。 |

## 相关

- [[cognition/memory/api]]（`Memory` 门面）
- [[cognition/memory/maintenance]]（谁建索引）
- [[session]]（`entry_id` 指回的树）
