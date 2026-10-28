---
tags: [storage, design, orm]
所属模块: src/sec/storage/models.py
---

# ORM 模型设计

> 对应源码：`src/sec/storage/models.py`

## 职责（先看这个）

**models = 数据库的「表结构」**：定义 sessions / messages / checkpoints 三张表的 ORM 映射，承载会话元信息、消息历史、检查点，以及**乐观锁版本号、会话树、usage 汇总**。

## 核心抽象（重点代码 + 说明）

### 1. SessionRow（sessions 表）

```python
class SessionRow(Base):
    __tablename__ = "sessions"
    id: str              # 主键
    version: int         # 乐观锁版本号（并发写冲突校验）
    active_leaf_id: str | None  # 活动分支（会话树的当前叶节点）
    status: str          # 会话状态（关联 [[state]]）
    tokens_input: int = 0       # ┐
    tokens_output: int = 0      # │ usage 汇总
    tokens_reasoning: int = 0   # │ （借鉴 sleuth：会话元信息直接带）
    tokens_cache_read: int = 0  # │
    tokens_cache_write: int = 0 # │
    cost: float = 0.0           # ┘
    created_at: float
    updated_at: float
```

**设计要点**：
- `version`：乐观锁——每次写校验版本，冲突则拒绝（多实例一致性基础）
- `active_leaf_id`：会话树的「当前分支」标记
- token/cost 汇总字段：**直接存会话级汇总**，而非每次从 messages 聚合（借鉴 sleuth 的 SessionRecord）

### 2. MessageRow（messages 表）

```python
class MessageRow(Base):
    __tablename__ = "messages"
    id: str
    session_id: str      # 外键 → sessions.id（索引）
    parent_id: str | None  # 父消息 id（会话树，P2 线性时恒 None）
    role: str            # 消息角色（冗余，便于查询）
    content: str         # JSON 序列化的消息（message_to_dict）
    timestamp: float     # 索引
```

### 3. CheckpointRow（checkpoints 表）

```python
class CheckpointRow(Base):
    __tablename__ = "checkpoints"
    id: str
    session_id: str      # 索引
    state: str           # JSON 序列化的状态快照
    timestamp: float
```

## 关键决策

### 决策 1：消息用 JSON 序列化存储，而非 ORM 逐项映射

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. JSON 序列化 | content 存 `message_to_dict` 的 JSON | 简单，复用序列化 | 难按字段查询 | 中 |
| B. ORM 逐项映射 | 每个消息字段一列 | 可精细查询 | 消息结构变要改表 | 低 |

**选择 A**。消息结构复杂（content 是块列表），JSON 序列化复用已有能力；`role`/`session_id` 冗余列已覆盖常用查询。

### 决策 2：sessions 表汇总 usage，而非每次从 messages 聚合

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 每次聚合 | 用时 SUM(messages.usage) | 无冗余 | 每次查询要聚合，慢 | 低 |
| B. sessions 汇总字段 | 会话表存 token/cost 汇总 | 查询快 | append 时同步更新 | 高 |

**选择 B**（借鉴 sleuth）。append 消息时同步累加汇总字段，读会话元信息时直接拿到用量，无需聚合。

### 决策 3：乐观锁 version + 会话树字段，现在就预留

| 字段 | 用途 | 借鉴 |
| --- | --- | --- |
| `version` | 并发写冲突校验（多实例一致性） | sec-main 的 expected_version |
| `active_leaf_id` | 会话树的当前分支 | sec-main 的会话树 |
| `parent_id` | 消息树形关系 | sec-main 的 entries.parent_id |

**现在就建**，避免将来改表结构（P2 线性时 `parent_id`/`active_leaf_id` 恒 None/最新，字段已就位）。

## 参考分析（开源框架）

| 框架 | 表设计 | 借鉴点 |
| --- | --- | --- |
| **SQLAlchemy**（开源） | Declarative ORM | 表映射 |
| **LangChain** | 消息 JSON 序列化 | 序列化存储 |

本设计在业界共识（sessions+messages 两表 + JSON 序列化）基础上，吸收 sec-main（乐观锁 + 会话树）和 sleuth（usage 汇总）的实战经验。

## 相关

- [[engine]]（表建在哪）
- [[message]]（message_to_dict 序列化）
- [[session_store]] / [[checkpoint_store]]（读写表）
- [[通用Agent SDK架构]]
- [[项目目录结构]]
