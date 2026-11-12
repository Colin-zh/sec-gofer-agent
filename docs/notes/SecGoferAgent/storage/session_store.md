---
tags: [storage, design]
所属模块: src/sec/storage/session_store.py
---

# 会话存储设计

> 对应源码：`src/sec/storage/session_store.py`
> 精华版：只记决策与关键机制。

## 职责（先看这个）

**session_store = 会话树的持久化**：加载/追加树节点、维护 active_leaf、乐观锁防并发冲突。

```python
store = SessionStore()                            # 按配置创建（SQL 或内存）
snapshot = await store.load(session_id, user_id=user_id)   # 加载（校验归属，不匹配返回 None）
version = await store.append(session_id, expected_version=0, entries=[...], active_leaf_id="e3")
# 每轮：加载 → 处理 → 追加节点批次（带版本号，防并发冲突）
```

## 核心抽象（重点代码 + 说明）

### 1. SessionEntry / SessionSnapshot

```python
@dataclass(frozen=True, slots=True)
class SessionEntry:
    id: str                        # 节点 id
    parent_id: str | None          # 父节点；根为 None
    message: AnyMessage            # 消息内容

@dataclass(frozen=True, slots=True)
class SessionSnapshot:
    id: str
    version: int                   # 乐观锁版本号
    status: str
    active_leaf_id: str | None     # 当前分支叶子
    entries: tuple[SessionEntry, ...]   # 树节点集合
```

### 2. 抽象接口 `SessionStoreProtocol`

```python
class SessionStoreProtocol(Protocol):
    @property
    def database(self) -> Database | None: ...
    async def create_session(self, session_id, status="idle", *, user_id="local") -> None: ...
    async def load(self, session_id, *, user_id=None) -> SessionSnapshot | None: ...
    #   user_id=None → 不校验归属（内部一致性检查，调用方已持有经归属校验的 Session）
    async def append(self, session_id, expected_version, entries, active_leaf_id) -> int: ...
    async def delete(self, session_id, expected_version) -> None: ...
    async def update_status(self, session_id, status) -> None: ...
    async def update_active_leaf(self, session_id, expected_version, active_leaf_id) -> int: ...
    async def update_metadata(
        self, session_id: str, expected_version: int, entry_id: str,
        metadata: dict[str, Any], *, transaction: AsyncSession | None = None,
        expected_metadata: dict[str, Any] | None = None,
    ) -> int: ...
```

只规定「能干什么」（建会话、加载树、追加节点批次、删除），不规定怎么实现。

### 3. 门面 + 委托（统一入口按 backend 选择）

```python
class SessionStore:                       # 门面（调用方只认它）
    def __init__(self, backend="in_memory"|"database", database=None):
        self._store = (InMemorySessionStore() if backend == "in_memory"
                       else DatabaseSessionStore(database))   # 委托给具体 adapter

    async def append(self, session_id, expected_version, entries, active_leaf_id):
        return await self._store.append(session_id, expected_version, entries, active_leaf_id)
```

借鉴 sec-main：统一入口 `SessionStore(backend=...)`，内部委托给 SQL / 内存实现。

### 4. 乐观锁（`expected_version`）

```python
async def append(self, session_id, expected_version, entries, active_leaf_id) -> int:
    # 写入时校验 sessions.version == expected_version
    # 不匹配 → 抛 VersionConflictError（并发写被拒）
    # 匹配 → 插入节点批次 + 更新 active_leaf_id + version += 1 + 汇总 usage，返回新版本
```

**关键**：每次写都带 `expected_version`——多实例并发操作同一会话时，后写方因版本不匹配被拒。

### 5. 入口解析 `_resolve_backend` + `from_settings`

```python
def _resolve_backend() -> str:
    settings = Settings.from_env()
    if settings.storage_backend is not None:       # ① 显式配置
        return settings.storage_backend
    return "database" if settings.database_url else "in_memory"   # ②③

SessionStore()                        # 走 _resolve_backend()
SessionStore.from_settings(settings)  # 用给定 settings（测试/多环境）
create_store(settings)                # 旧别名，等价于 from_settings
```

**为什么不直接 `backend: str = "in_memory"`**：只配了 `SEC_DATABASE_URL` 却没配
`SEC_STORAGE_BACKEND` 时，默认值会静默退化成内存 → 生产上「重启后历史全没」且不报错。

### 6. 惰性建表 `_ready` + 缺表语义

```python
async def _ready(self) -> None:              # create_session / append 等写路径入口
    if self._schema_ready: return
    async with self._lock():                 # 按 loop 重建（run_sync 每次新 loop）
        if self._schema_ready: return
        if self._ensure_schema:
            await self._db.create_tables()   # create_all(checkfirst=True)
        self._schema_ready = True
```

| 场景 | `load()` | 写方法 |
| --- | --- | --- |
| `ensure_schema=True`，缺表 | 建表 → `None` | 建表 → 写 |
| `ensure_schema=False`，缺表 | **`None`**（无历史，不报错） | **`StorageError`**（带修法） |

**为什么不在 `__init__` 建表**：那是同步方法，建表是 async。只能在第一次 IO 时做。

**为什么 `load` 缺表返回 None**：`run()` 第一件事就是 `load`，「没有历史」是合法状态。

## 列表 / 重命名 / 分叉（`apps/server` 需求驱动）

三个方法原本打算在 server 里用公开 ORM 硬写，最终**收进 SDK**——因为它们都需要
「理解会话树」，客户端多一个就多一份重复实现。

### `list_sessions(user_id=, status=, limit=, offset=)`

```python
items = await store.list_sessions(user_id="alice", limit=20)
# tuple[SessionSummary, ...]，按 updated_at 倒序
```

`SessionSummary`（含 `preview`：首条用户消息摘要） **不含消息正文**（列表页不需要）：

```python
@dataclass(frozen=True, slots=True)
class SessionSummary:
    id: str
    user_id: str
    name: str
    status: str
    created_at: float
    updated_at: float
    message_count: int      # GROUP BY 统计，不是读全文
    tokens_input: int
    tokens_output: int
    cost: float

    @property
    def display_name(self) -> str:
        return self.name or self.id[:8]      # 空名回落 id 前缀
```

### `rename(session_id, name, user_id=)`

- 空白 → 清除名称（UI 回落到 id 前缀）
- 折叠连续空白 + 限长 200
- **不用乐观锁**：重命名冲突无所谓（后写赢），且它不是树写入
- 越权（`user_id` 不匹配）抛 `StorageError`

### `fork(session_id, from_entry_id=, new_session_id=, user_id=, name=)`

从某条消息分叉出**新会话**，复制「从根到该消息」的路径。

**关键约束**：`messages.id` 是全局主键 → **entry id 必须全部重新分配**，
并同步重建 `parent_id` 映射（包括 `first_kept_id` 的 compaction 指针）。

```
原会话 s1:  e0 → e1 → e2
fork(from=e1)  →  新会话 s9: a1 → a2      （a1/a2 是 new_id()）
                              parent 链连续、active_leaf 指向 a2
```

**不复制**：`pending_approval`（审批队列属于那一次 run）、累计用量（`totals` 归零，
因为分叉后是新的花费）。

### `SessionRow.name` 的轻量迁移

给已存在的库加列不能靠 `create_all`（它不 ALTER）。所以 `create_tables()` 里补了一步：

```python
def _add_missing_columns(sync_conn):
    for table, column, ddl in (("sessions", "name", "VARCHAR(200) DEFAULT ''"),):
        if column not in inspector.get_columns(table):
            sync_conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
```

只做 `ADD COLUMN`，不重建表——老库升级不丢历史。以后加字段在这里登记。

## 关键决策

### 决策 1：树型 append（节点批次 + active_leaf），而非线性单条

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 线性 append_message | 单条消息追加 | 简单 | 无法分支 |
| B. 树 append 批次 | 节点批次 + parent_id + active_leaf | 分支、fork | 批次管理 |

**选择 B**。会话树（[[session]]）需要 `parent_id` + `active_leaf_id`，append 一次提交一个 turn 的节点链（`parent_id` 首尾相连）。

### 决策 2：抽象接口 + 门面委托 + 工厂

接口与实现分离，可 SQL/内存切换，调用方一行拿到 store。

### 决策 3：乐观锁（expected_version）

多实例并发一致性：后写方版本不匹配被拒。参考 sec-main 的乐观锁 + 门面。

### 决策 4：first_kept_id 持久化，不需要 update_parent

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 重接 parent | 改节点 parent | 回溯简单 | 改写历史、需 update_parent |
| B. first_kept_id 标记 | summary 节点存保留起点 | 历史不可变、只 append | MessageRow 加一列 |

**选择 B**。对齐 [[session]] 决策 4（B 方案）：summary 节点 `first_kept_id` 存保留起点，只 append 不改历史（不需 update_parent）。

### 决策 5：update_active_leaf 用于 fork（切分支）

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. fork 后首次 append 更新 | 不单独持久化切换 | 复用 append | fork 后不 append 则切换丢（崩溃恢复错） |
| B. update_active_leaf 单独持久化 | fork 时立即更新 active_leaf_id | 切换即时落盘 | 多一个操作 |

**选择 B**。fork 切换 `active_leaf_id` 后立即持久化（乐观锁），崩溃恢复时 active_leaf 正确指向新分支。

## turn 标记持久化契约

`update_metadata` 已支持同一 Database 的调用方 AsyncSession：事务内完成版本校验和 consolidated 标记写入，不自行 commit；原独立调用仍自行提交。`store.database` 在 SQL 后端返回构造时传入的同一个 Database 对象，内存后端返回 None，供维护调用方做 `is` 身份校验。SQL 后端拒绝其他引擎的 transaction；内存后端传 transaction 明确抛 ValueError，不模拟两次提交。事务提交成功后由维护调用方同步 Session，接入流程见 [[记忆总览#维护操作与 hook 接入]]。

**已有事实**：load 返回全部树节点，Session.collect 负责活跃路径排序；数据库 append 当前逐消息调用，事务内更新版本/active_leaf、插入节点和累加模型 token usage，不是只在完整 turn 后落盘。

核心设计统一见 [[记忆总览#决策 5：怎样记录已经整理的来源（已确认）]]。来源读取复用 load + Session.collect；任务起点随 user append 保存，正常结束后更新既有节点框架 metadata。

`update_metadata(session_id, expected_version, entry_id, metadata, *, transaction=None, expected_metadata=None) -> int` 在原有 metadata 上浅合并传入键并返回 `expected_version + 1`。校验 session/entry/expected_version，修改 JSON metadata 并递增 version，不改正文、parent、first_kept_id、active_leaf、status 或 usage；SQL/内存一致。版本冲突沿用 VersionConflictError，节点缺失或不属于会话抛 ValueError，失败不递增版本。

`expected_metadata` 是可选的逐键精确相等前置条件：每个键必须存在且值等于期望值；未提供的键不检查。嵌套对象按整体相等检查，不递归部分匹配，缺失键不等同 None。用 `expected_metadata={"sec.turn": original_turn}` 防止已读来源的框架标记被覆盖；不一致抛 VersionConflictError。SQL 在版本更新取得写锁后检查来源，使用保存点保证校验失败即使被调用方捕获也不残留版本变更；SQLite 先执行无变化 DML 启动真实外层事务，保证外层 rollback 生效。事务内刷新消息并 flush，保留原 JSON 中其余字段；不新增表、事件存储或 Memory 依赖。

维护调用方先用 `update_metadata(..., expected_metadata=end.message.metadata, transaction=transaction)` 校验来源并递增版本，再通过 [[vector_store]] 写入事实/索引；事实与覆盖在同一事务提交，失败整体回滚。整理成功状态由维护操作写入，hook 接入与来源策略统一见 [[记忆总览#维护操作与 hook 接入]]，本层不重复选型。验证重启往返、版本冲突、更新失败和 usage 不重复；内存后端不承诺跨进程恢复。

## 参考分析（开源框架）

| 框架 | 会话存储 | 借鉴点 |
| --- | --- | --- |
| **sec-main** | 树 + 乐观锁 + 门面 | append 批次 + active_leaf + expected_version |
| **sleuth** | 工厂 + usage 汇总 | create_store 从配置创建 |
| **pi**（开源） | 会话树持久化 | 树节点 + active branch |

本设计复用「树 append 批次 + active_leaf + 乐观锁 + 门面 + 工厂」。

### session 级用量汇总（P1-5）

```python
@dataclass(frozen=True, slots=True)
class SessionTotals:
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
```

- **写侧**：`append` 时对每条 `AssistantMessage.usage` 累加到 `SessionRow.tokens_*` / `cost`（只汇总已报告字段）。
- **读侧**：`load()` 带 `SessionSnapshot.totals`；`load_totals(session_id, user_id=)` 是轻量单行查询。
- **归属（F1）**：`SessionRow.user_id` 列 + `index`；`load`/`load_totals` 传 `user_id` 时校验，
  不匹配返回 `None` / 空汇总——**不泄露「存在但无权」**。归属校验只在边界做一次（`run()` 入口），
  内部维护流程的 `store.load(session.id)` 传 `None` 跳过重复检查。
- **内存后端**：`_compute_totals(entries)` 现算（无 DB）。

## 对应实现

> `src/sec/storage/session_store.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 37 | `class SessionEntry` | 会话树节点。 |
| 47 | `class SessionSnapshot` | 会话树快照（加载结果）。 |
| 129 | `class SessionStoreProtocol` | 会话存储抽象协议。 |
| 220 | `class SessionStore` | 门面：统一入口，按 backend 委托给具体实现。 |
| 341 | `class DatabaseSessionStore` | SQLAlchemy 实现（生产，落盘，多实例共享）。 |
| 665 | `class InMemorySessionStore` | 内存实现（测试/单机，快）。 |
| 805 | `def create_store` | 从 Settings 创建会话存储（向后兼容的别名）。 |

## 相关

- [[models]]（表结构：messages.parent_id + sessions.active_leaf_id）
- [[session]]（会话树内存对象）
- [[engine]]（Database 连接）
- [[session]]（会话树内存对象）
- [[存储总览]]
- [[存储总览]]
