# 第 4 课：多轮对话

> 📁 代码：`tutorial/04-session.py`
> ⏱ 10 分钟

## 🎯 目标

让对话**记得住**，并且**重启后能接着聊**。

关键：`session_id` 是断点，但**前提是你自己持有一个 `store`**。

---

## 🔀 存储后端：SQLite / PostgreSQL

本课**不用额外开关**，直接用 `.env` 里的 `SEC_DATABASE_URL`：

```python
db_url = settings.database_url or "sqlite+aiosqlite:///tutorial-session.db"
```

| `.env` 里的 `SEC_DATABASE_URL` | 实际用的后端 |
| --- | --- |
| `postgresql+asyncpg://...` | **PostgreSQL**（pgvector 原生向量 + HNSW） |
| 空 / 没配 | **SQLite**（`sqlite+aiosqlite:///tutorial-session.db`，零依赖） |

两条路都实测跑通过——行为一致，只有延迟和规模不同。
PostgreSQL 需要 `pgvector` 扩展（本仓库 `.env` 已配好）。

---

## 📝 代码

```python
from sec import Agent, Settings
from sec.storage import SessionStore

settings = Settings.from_env()
db_url = settings.database_url or "sqlite+aiosqlite:///tutorial-session.db"
store = SessionStore("database", Database(db_url))   # ← 关键：自己持有
agent = Agent(name="assistant", instructions="你是一个助手，记住用户告诉你的事。")

# 第一轮
first = agent.run_sync("我叫 Howl，我的项目叫 sec-gofer-agent。", settings=settings, store=store)
print(first.session_id)

# 第二轮：传回 session_id
second = agent.run_sync(
    "我叫什么？项目叫什么？",
    settings=settings,
    store=store,                    # ← 同一个 store
    session_id=first.session_id,    # ← 同一个会话
)
```

实测：

```text
第 1 轮: 好的，Howl，我记住了：
        - 你的名字：**Howl**
        - 你的项目：**sec-gofer-agent**
session_id: 01a1baf6fffc757fa3eb6871e071c65b
第 2 轮: 你叫 **Howl**，你的项目叫 **sec-gofer-agent**。

--- 会话里的 4 条消息 ---
  [0] user      我叫 Howl，我的项目叫 sec-gofer-agent。
  [1] assistant 好的，Howl，我记住了：...
  [2] user      我叫什么？项目叫什么？
  [3] assistant 你叫 **Howl**，你的项目叫 **sec-gofer-agent**。
```

---

## 🔍 逐行讲

### 代码 1：`store` 必须自己持有 —— 这是最容易踩的坑

```python
# ✅ 传同一个 store
store = SessionStore()
first = agent.run_sync("我叫 Howl", settings=s, store=store)
second = agent.run_sync("我叫什么？", settings=s, store=store, session_id=first.session_id)
# → 模型：你叫 Howl

# ⚠️ 不传 store：每次 run 新建一个 store 实例
first = agent.run_sync("我叫 Howl", settings=s)
second = agent.run_sync("我叫什么？", settings=s, session_id=first.session_id)
```

**为什么不传就丢历史**：`run()` 里 `store = store or SessionStore()`——不传就**新建实例**。

| 你的配置 | 不传 `store` 的后果 |
| --- | --- |
| 没配数据库（内存后端） | 新实例 = 空内存 → **读不到历史** |
| 配了 `SEC_DATABASE_URL` | 新实例连**同一个库** → 历史还在（只是每次新建连接池） |

**这个坑很隐蔽**：不报错，只是「模型不记得」——你会怀疑是模型的问题。

**结论**：想续跑就自己持有 `store`，别依赖默认行为。

### 代码 2：两种 store 后端

```python
store = SessionStore()                        # 读配置（推荐）
store = SessionStore("in_memory")             # 强制内存
store = SessionStore("database", db)          # 显式数据库
```

**不传 `backend` 时的默认规则**（三条，按顺序）：

```
① SEC_STORAGE_BACKEND 显式配置   → 用它
② 未配置但 SEC_DATABASE_URL 有值 → database
③ 两个都没有                     → in_memory
```

**为什么要有②**：只配了数据库地址就说明你要落库。少配一个开关就静默退化成内存，
在生产上表现为「重启后历史全没」，而且不报错。

| 后端 | 跨进程 | 适合 |
| --- | --- | --- |
| `in_memory` | ❌ | 开发 / 测试 / 单次脚本 |
| `database` | ✅ | 生产（必须用**文件** URL，`:memory:` 每次是新库） |

**建表不用你操心**：`database` 后端在**首次写入前**自动建缺失的表
（`create_all(checkfirst=True)`）。生产上用 alembic 等迁移工具管 schema 时关掉：

```python
store = SessionStore("database", db, ensure_schema=False)
```

### 代码 3：`session_id` 的语义

```python
result.session_id = "01a1b961abb4740a8023fe88b0fd42ae"   # UUIDv7（按时间递增）
```

| 场景 | 行为 |
| --- | --- |
| 不传 `session_id` | 新建会话（生成 UUIDv7） |
| 传 `session_id`（存在 + 属于你） | 恢复历史 |
| 传 `session_id`（不存在） | 用这个 id 创建（支持预分配） |
| 传 `session_id`（**属于别人**） | **报错**，绝不覆盖 |

**最后一条**是安全约束：否则 bob 传 alice 的 id 会清空 alice 的历史。

### 代码 4：会话里存的是「消息树」

```python
for index, message in enumerate(second.messages):
    print(f"[{index}] {message.role} {message.text[:40]}")
```

```
[0] user      我叫 Colin...
[1] assistant 记住了，Colin...
[2] user      我叫什么？...
[3] assistant 你叫 Colin...
```

**`result.messages` 是完整历史**（这次 run 的所有消息，含从树恢复的旧消息）。

---

## ✋ 练习

### 练习 1：验证「不传 store 会怎样」（2 分钟）

把两次调用的 `store=store` 都删掉，再跑一次。

**观察**：取决于你的配置——

| 配置 | 结果 |
| --- | --- |
| 什么都没配（内存） | 第二轮说「我不知道」 |
| 配了 `SEC_DATABASE_URL` | 仍然记得（同一个库），但每次新建连接池 |

**这个差别本身就是知识点**：默认行为跟着配置走，所以别依赖它。

### 练习 2：验证「服务重启不丢」（3 分钟）

把 `store` 固定到本地 SQLite 文件：

```python
from sec.storage import Database

store = SessionStore("database", Database("sqlite+aiosqlite:///tutorial.db"))
```

**不需要手动建表**——首次写入会自动建。

跑两次（**两次进程**，中间不删 `tutorial.db`），第二次用第一次打印的 `session_id`。

**这就是「服务重启不丢」的最小验证。**

注意第二次进程里 `store` 是**新实例**，但数据在库里，所以照样能续跑。

### 练习 3：看消息树的结构（2 分钟）

```python
print(session_id := second.session_id)
snapshot = await store.load(session_id, user_id="local")
for entry in snapshot.entries:
    print(f"  {entry.id[:8]} parent={entry.parent_id[:8] if entry.parent_id else 'root'}")
```

**观察**：每个消息有 `parent_id`——这是一棵**树**，不是列表。

---

## ⚠️ 常见坑

### 坑 1：`session_id` 传了但历史没恢复

**原因**：没传 `store`，且后端是内存（见上表）。

### 坑 2：`SessionStore("database")` 报 `requires a Database`

**原因**：既没传 `db`，`.env` 也没配 `SEC_DATABASE_URL`。

**解决**：二选一，或干脆 `SessionStore()` 让它按配置推断。

### 坑 3：`run_sync` 连调两次报 `Event loop is closed`

**原因**：`run_sync` 每次新建事件循环，而数据库连接池绑在**旧的**循环上。

**当前已处理**：`run_sync` 在循环关闭前主动释放连接，下次调用自动重建
（代价是连接池不复用——脚本没问题，长跑服务请用 `run()`）。

### 坑 4：`sqlite+aiosqlite:///:memory:` 无法续跑

**原因**：`:memory:` 是「每次连接一个新库」，不是「进程内共享」。

**解决**：用文件 URL（`sqlite+aiosqlite:///sec.db`），或干脆用 `in_memory` 后端。

---

## 📌 小结

1. **续跑 = `session_id` + **你持有的 `store`**（不传就新建实例，行为跟配置走）
2. **`SessionStore()` 读配置**：显式配置 > 有 `DATABASE_URL` > 内存
3. **`in_memory` 进程内、`database` 跨进程**（后者必须用文件 URL）
4. **缺表自动建**；生产用迁移工具时传 `ensure_schema=False`
5. **会话归属校验**：别人的 `session_id` 读不到（返回 `None`，不泄露存在性）

---

## 下一课

第 5 课：**长期记忆**——不只是记住这次对话，还要记住「这个用户喜欢什么」。
