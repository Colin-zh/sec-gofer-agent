# 第 4 课：多轮对话

> 📁 代码：`tutorial/04-session.py`
> ⏱ 10 分钟

## 🎯 目标

让对话**记得住**，并且**重启后能接着聊**。

关键：`session_id` 是断点，但**前提是你自己持有一个 `store`**。

---

## 📝 代码

```python
from sec import Agent, Settings
from sec.storage import SessionStore

settings = Settings.from_env()
store = SessionStore("in_memory")        # ← 关键：自己持有
agent = Agent(name="assistant", instructions="你是一个助手，记住用户告诉你的事。")

# 第一轮
first = agent.run_sync("我叫 Colin，我的项目叫 sec-gofer-agent。", settings=settings, store=store)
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

```
第 1 轮: 记住了，Colin。你的项目叫 sec-gofer-agent。
session_id: 01a1b961abb4740a8023fe88b0fd42ae
第 2 轮: 你叫 Colin，项目叫 sec-gofer-agent。

--- 会话里的 4 条消息 ---
  [0] user      我叫 Colin，我的项目叫 sec-gofer-agent。
  [1] assistant 记住了，Colin。你的项目叫 sec-gofer-agent。
  [2] user      我叫什么？项目叫什么？
  [3] assistant 你叫 Colin，项目叫 sec-gofer-agent。
```

---

## 🔍 逐行讲

### 代码 1：`store` 必须自己持有 —— 这是最容易踩的坑

```python
# ❌ 不传 store：每次 run 新建一个空存储
first = agent.run_sync("我叫 Colin", settings=s)
second = agent.run_sync("我叫什么？", settings=s, session_id=first.session_id)
# → 模型：我不知道你的名字

# ✅ 传同一个 store
store = SessionStore("in_memory")
first = agent.run_sync("我叫 Colin", settings=s, store=store)
second = agent.run_sync("我叫什么？", settings=s, store=store, session_id=first.session_id)
# → 模型：你叫 Colin
```

**为什么**：`run()` 里 `store = store or create_store(settings)`——不传就**新建**。
新建的 `in_memory` 存储是空的，所以读不到上次的会话。

**这个坑很隐蔽**：不报错，只是「模型不记得」——你会怀疑是模型的问题。

### 代码 2：两种 store 后端

```python
store = SessionStore("in_memory")                        # 进程内，退出即丢
store = SessionStore("database", db)                     # 落库，跨进程续跑
store = SessionStore("database")                         # 读 SEC_DATABASE_URL
```

| 后端 | 跨进程 | 适合 |
| --- | --- | --- |
| `in_memory` | ❌ | 开发 / 测试 / 单次脚本 |
| `database` | ✅ | 生产（必须用**文件** URL，`sqlite://` 而非 `:memory:`） |

**`SessionStore("database")` 不传 `db`**：从 `.env` 的 `SEC_DATABASE_URL` 建。
两者都没有 → 明确报错（不静默）。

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

### 练习 1：验证「不传 store 就不记得」（2 分钟）

把 `store=store` 删掉，再跑一次。

**观察**：第二轮模型说「我不知道」。**这就是那个坑。**

### 练习 2：换成 database 后端（3 分钟）

```python
from sec.storage import Database

db = Database("sqlite+aiosqlite:///tutorial.db")
# 需要先 await db.create_tables()
store = SessionStore("database", db)
```

跑两次（**两次进程**，中间不删 `tutorial.db`），观察会话是否还在。

**这就是「服务重启不丢」的最小验证。**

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

**原因**：没传 `store`（见上）。

### 坑 2：`SessionStore("database")` 报 `requires a Database`

**原因**：既没传 `db`，`.env` 也没配 `SEC_DATABASE_URL`。

**解决**：二选一。

### 坑 3：`sqlite+aiosqlite:///:memory:` 无法续跑

**原因**：`:memory:` 是「每次连接一个新库」，不是「进程内共享」。

**解决**：用文件 URL（`sqlite+aiosqlite:///sec.db`）。

---

## 📌 小结

1. **续跑 = `session_id` + **你持有的 `store`**（不传 store 就新建，历史读不到）
2. **`in_memory` 进程内、`database` 跨进程**（后者必须用文件 URL）
3. **会话归属校验**：别人的 `session_id` 读不到（返回 `None`，不泄露存在性）

---

## 下一课

第 5 课：**长期记忆**——不只是记住这次对话，还要记住「这个用户喜欢什么」。
