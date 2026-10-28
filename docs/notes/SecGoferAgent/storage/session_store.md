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
store = create_store(settings)                    # 工厂：按配置创建（SQL 或内存）
snapshot = await store.load(session_id)           # 加载会话树（entries + active_leaf）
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
    async def create_session(self, session_id, status="idle") -> None: ...
    async def load(self, session_id) -> SessionSnapshot | None: ...
    async def append(self, session_id, expected_version, entries, active_leaf_id) -> int: ...
    async def delete(self, session_id, expected_version) -> None: ...
    async def update_status(self, session_id, status) -> None: ...
    async def update_active_leaf(self, session_id, expected_version, active_leaf_id) -> int: ...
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

### 5. 工厂 `create_store`（从 Settings 创建）

```python
def create_store(settings: Settings, backend: str | None = None) -> SessionStore:
    kind = backend or settings.storage_backend
    if kind == "database":
        return SessionStore(backend="database", database=Database(settings.database_url))
    return SessionStore(backend="in_memory")
```

借鉴 sleuth：从配置读 backend，工厂创建对应实现。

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

## 参考分析（开源框架）

| 框架 | 会话存储 | 借鉴点 |
| --- | --- | --- |
| **sec-main** | 树 + 乐观锁 + 门面 | append 批次 + active_leaf + expected_version |
| **sleuth** | 工厂 + usage 汇总 | create_store 从配置创建 |
| **pi**（开源） | 会话树持久化 | 树节点 + active branch |

本设计复用「树 append 批次 + active_leaf + 乐观锁 + 门面 + 工厂」。

## 相关

- [[models]]（表结构：messages.parent_id + sessions.active_leaf_id）
- [[session]]（会话树内存对象）
- [[engine]]（Database 连接）
- [[session]]（会话树内存对象）
- [[通用Agent SDK架构]]
- [[项目目录结构]]
