---
tags: [storage, design, orm]
所属模块: src/sec/storage/models.py
---

# ORM 模型设计

> 对应源码：`src/sec/storage/models.py`
> **当前实现说明。** SDK 目标模型拆分方案见 [[storage/models/模型总览]]；拆分尚未实现。

## 职责（先看这个）

**models = 数据库的「表结构」**：定义 sessions / messages 两张关系表 + 三张向量表（语义/情景/知识）的 ORM 映射，承载会话元信息、消息历史、长期记忆，以及**乐观锁版本号、会话树、usage 汇总**。

[[cognition/procedural/程序记忆总览]] 使用文件资源，不定义 ORM 模型或向量表；开发阶段已移除旧向量方案，不提供数据迁移兼容层。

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
    parent_id: str | None  # 父消息 id（会话树）
    first_kept_id: str | None  # summary 节点专用：保留起点（firstKeptEntryId，压缩标记）
    role: str            # 消息角色（冗余，便于查询）
    content: str         # JSON 序列化的消息（message_to_dict）
    timestamp: float     # 索引
```

## 关键决策

### 决策 0：三张向量表（长期记忆），字段差异总表

三张向量表承载 [[记忆总览]] 的长期记忆（L2 情景 / L3 语义 / 知识库）。**全部独立列**（不用 JSON 存差异，字段 SQL 可查、类型安全）：

| 字段 | semantic | episodic | knowledge | 含义 | 为什么存在/删除 |
| --- | --- | --- | --- | --- | --- |
| id | ✅ | ✅ | ✅ | 主键 | 通用 |
| content | ✅ | ✅ | ✅ | 内容文本 | 通用 |
| embedding | ✅ | ✅ | ✅ | 归一化向量 | 通用 |
| type | ✅ | ✅ | ✅ | 内容类型（过滤） | 通用，各表取值不同 |
| scope | ✅ | ✅ | ✅ | 多租户作用域（过滤） | 通用 |
| updated_at | ✅ | ✅ | ✅ | 更新时间（首次即创建） | 通用 |
| expires_at | ✅ | ✅ | ✅ | 过期时间（null=永久） | 通用 |
| source | ✅ | ✅ | ❌ | 来源：user/assistant（可空） | semantic/episodic 有「谁说的」；knowledge 预灌入无来源，删 |
| subject | ✅ | ❌ | ❌ | 主语（关于谁） | 只 semantic 有「关于谁」；事件/文档无，删 |
| confidence | ✅ | ❌ | ❌ | 置信度 | 只 semantic（事实/推断）有可信度问题，删于其他 |
| session_id | ❌ | ✅ | ❌ | 来源会话 | 只 episodic 追溯「哪次会话」，删于其他 |
| entry_id | ❌ | ✅ | ❌ | 来源树节点 | 只 episodic 回溯原始消息，删于其他 |
| kind | ❌ | ✅ | ❌ | 事件类型（message/tool_call/tool_result） | 只 episodic 分事件类型，删于其他 |
| source | ❌ | ❌ | ✅ | 知识来源文档 | 只 knowledge 标「来自哪」，删于其他 |
| dedup_key | ❌ | ❌ | ❌ | （已删） | 幂等用向量相似度，不存 hash（见 [[semantic]] 决策 2） |

**共同列**（7 个）：id / content / embedding / type / scope / updated_at / expires_at
**差异列**：各表按语义需要定义。

> **embedding 列的多后端声明**（见 [[vector_store]] 决策 3）：
> - SQLite：`Text`（JSON 序列化向量），暴力余弦检索
> - PostgreSQL：`Text().with_variant(PgVector(), "postgresql")`（原生 vector 列，无维度）；三张向量表共用此声明。
> - openGauss 工厂分支复用原生 SQL，无单独 DataVec variant；驱动兼容性与真实查询未验证。HNSW 索引需部署 DDL。
> - 两后端能力对齐（都做向量检索），只是存储格式与检索方式不同。

> 时间管理：只用 `updated_at`（每次更新刷新，首次即创建）+ `expires_at`（过期），不设单独 created_at/timestamp。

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
| `first_kept_id` | summary 节点的保留起点（压缩标记） | pi 的 CompactionEntry.firstKeptEntryId |

**现在就建**，避免将来改表结构（P2 线性时 `parent_id`/`active_leaf_id` 恒 None/最新，字段已就位；`first_kept_id` 在 [[context]] 压缩触发时填充）。

### turn 边界的存储映射

**当前表事实**：五张表没有 memory_turns/turn_start_id。MessageRow 已有 id/parent/role/content/timestamp/first_kept_id；content 序列化保留工具信息和 assistant.stop_reason。SessionRow 没有 scope 列，MessageRow.session_id/parent_id 当前未声明显式外键；不能仅凭字段名宣称数据库保证全部归属关系。

按 [[记忆总览#决策 5：怎样记录已经整理的来源（已确认）]] 的 metadata 选型，起止标记映射到现有 MessageRow.content JSON，无新表/列。字段语义与读取校验由 Session 负责，写入由 SessionStore 负责；本模块不另行决定进度位置或整理策略。

### 决策 5：情景来源幂等键（已实现）

EpisodicRow 声明 `UniqueConstraint("scope", "session_id", "entry_id", "kind", name="uq_episodic_source")`。相同来源重放不生成新行，不以文本 hash 吞掉其他来源的相同内容。`add_prepared` 在事务内先检查并返回既有 ID；维护先校验 SessionRow.version 串行化来源会话，唯一约束兜底。约束包含过期行，不自动重新插入过期来源。索引粒度为来源节点 + kind，没有块定位/表示版本字段。

现有数据库 `create_tables()` 仅建缺失表，不自动迁移已有表。已有 Episodic 表需部署迁移添加该约束（先清理冲突来源）；本次不新增迁移模块。

### 决策 6：向量后端支持范围

Semantic/Episodic/Knowledge.embedding 已统一 `_embedding_column()`（SQLite Text JSON / PostgreSQL vector），原生查询显式选择完整 metadata。已有 PostgreSQL Semantic 表需部署迁移把旧 Text 转成 vector；没有自动 ALTER。SQLite 已验证事务行为；真实 PostgreSQL/openGauss 检索仍需后端测试，不宣称原生后端已通过。

## 参考分析（开源框架）

| 框架 | 表设计 | 借鉴点 |
| --- | --- | --- |
| **SQLAlchemy**（开源） | Declarative ORM | 表映射 |
| **LangChain** | 消息 JSON 序列化 | 序列化存储 |

本设计在业界共识（sessions+messages 两表 + JSON 序列化）基础上，吸收 sec-main（乐观锁 + 会话树）和 sleuth（usage 汇总）的实战经验。

## 对应实现

> `src/sec/storage/models.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 22 | `class Base` | 所有 ORM 模型的基类。 |
| 26 | `class SessionRow` | 会话元信息。 |
| 47 | `class MessageRow` | 消息历史。 |
| 61 | `class SemanticRow` | 语义记忆（L3）：事实/偏好等。 |
| 84 | `class EpisodicRow` | 情景记忆（L2）：消息索引。 |
| 112 | `class KnowledgeRow` | 知识库（静态）：预灌入的 FAQ/文档。 |

## 相关

- [[engine]]（表建在哪）
- [[message]]（message_to_dict 序列化）
- [[session_store]]（读写表）
- [[存储总览]]
- [[storage/models/模型总览]]（目标：共享 Base 与 Session / Run / Cognition 模型拆分）
