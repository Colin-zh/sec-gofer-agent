# 第 9 课：多用户

> 📁 代码：`tutorial/09-multiuser.py`
> ⏱ 10 分钟
> 前提：`.env` 里配好 `EMBEDDING_*`

## 🎯 目标

**一个 Agent 实例**同时服务多个用户，数据不串。

核心：`user_id` 一处驱动四层隔离。

---

## 🔀 存储后端：SQLite / PostgreSQL

本课**不用额外开关**，直接用 `.env` 里的 `SEC_DATABASE_URL`：

```python
db_url = settings.database_url or "sqlite+aiosqlite:///:memory:"
```

**检索后端自动跟随**：`Database.backend` 按 URL 推断（`sqlite` → FTS5 + 暴力余弦，
`postgresql` → tsvector + pgvector），不用手写 `backend=`。

| `.env` 里的 `SEC_DATABASE_URL` | 实际用的后端 |
| --- | --- |
| `postgresql+asyncpg://...` | **PostgreSQL**（pgvector 原生向量 + HNSW） |
| 空 / 没配 | **SQLite**（`sqlite+aiosqlite:///:memory:`，零依赖） |

两条路都实测跑通过——行为一致，只有延迟和规模不同。
PostgreSQL 需要 `pgvector` 扩展（本仓库 `.env` 已配好）。

---

## 📝 代码

```python
agent = Agent(name="assistant", instructions="你是一个助手，记住用户说过的事。")

await memory.clear(scopes=("alice", "bob"))   # 从零开始，保证可复现
await memory.remember([Message.user("我的项目叫 Aurora")], scope="alice")
await memory.remember([Message.user("我的项目叫 Phoenix")], scope="bob")

alice = await agent.run("我的项目叫什么？", settings=..., cognition=cognition, store=store, user_id="alice")
bob = await agent.run("我的项目叫什么？", settings=..., cognition=cognition, store=store, user_id="bob")
```

实测（`.env` 指向 PostgreSQL 时）：

```text
=== alice ===
  回答： 你的项目叫 Aurora。
  session_id: 01a1b965b421 ...

=== bob（同一个 agent 实例）===
  回答： 你的项目叫 Phoenix。

=== 会话归属校验 ===
  bob 用 alice 的 session_id 读： None（✅ 隔离）

=== 记忆隔离校验 ===
  alice 查到 bob 的项目： 0 条（应为 0）
```

---

## 🔍 逐行讲

### 代码 1：`Agent` 是**无状态**的

```python
agent = Agent(name="assistant", instructions="...")   # 一个实例

await agent.run(..., user_id="alice")     # 服务 alice
await agent.run(..., user_id="bob")       # 服务 bob
```

**为什么能共享**：`Agent` 只有 6 个纯声明字段，**没有**用户身份、会话、已加载的记忆。

| 放进 Agent = 不能共享 | 归属 |
| --- | --- |
| `memory` | `run()` 参数（基础设施，共享） |
| `user_id` | `run()` 参数 |
| `session_id` | `run()` 参数 |
| `model` / `max_steps` | `Settings` |

### 代码 2：`user_id` 驱动四层隔离

```
user_id="alice"
  ├── ① 会话归属       store.load(session_id, user_id=)
  ├── ② 记忆 scope     memory.retrieve(scopes=("alice",))
  ├── ③ procedural 用户 ProceduralContext(user_id="alice")
  └── ④ 审计事件       retrieve_completed.scopes=("alice",)
```

**一个参数，四处生效**——不需要你写 4 次。

### 代码 3：跨用户读 `session_id` 会失败

```python
stolen = await store.load(alice.session_id, user_id="bob")
print(stolen)      # None
```

**返回 `None` 而不是报错**——不泄露「这个 session 存在」。

**并且**：bob 用 alice 的 `session_id` 跑 `run()` 会**报错**，绝不覆盖 alice 的数据：

```python
# runner 的三态处理
snapshot = await store.load(session_id, user_id=user_id)
if snapshot is not None:        # ① 有权 → 恢复
    return Session.from_snapshot(snapshot)
if await store.load(session_id) is not None:   # ② 存在但无权
    raise ValueError(f"session {session_id!r} is not available")
session = Session(id=session_id)                # ③ 不存在 → 创建
```

### 代码 4：记忆隔离的机制

```python
bundle = await memory.retrieve("项目叫什么", top_k=5, scopes=("alice",), use_gate=False)
# → WHERE scope IN ('alice')      ← 直接进 SQL，不是取完再过滤
```

**为什么必须进 SQL**：取完再过滤会让 `top_k` 被别人的数据占满 → 查不到自己的。

### 代码 5：procedural 也隔离（技能/规则）

```python
# 平台仓库：所有人共享（技能市场、公司制度）
SkillSource(repository=platform_repo)      # scope="platform" → 放行

# 用户仓库：每人一份（USER.md）
UserProfile("profiles/USER.md", repo_factory=user_repos)   # scope=user_id → 强制匹配
```

**资源归属按类型分**：

| 资源 | 隔离维度 | 理由 |
| --- | --- | --- |
| Skills | 无（平台共享） | 技能市场 |
| ExecutionRules | `workspace` + 路径 | 「支付模块要双人 review」 |
| UserProfile | `user_id` | 「我的偏好」 |

---

## ✋ 练习

### 练习 1：验证「一个实例服务两人」（2 分钟）

打印 `id(agent)`，确认两次调用是同一个对象。

**观察**：确实只有一个实例。

### 练习 2：故意串号（3 分钟）

```python
try:
    await agent.run("hi", settings=..., store=store, user_id="bob", session_id=alice.session_id)
except ValueError as exc:
    print(exc)
```

**观察**：`session 'xxx' is not available for this run`——**报错而不是覆盖**。

### 练习 3：看 `remember` 的 scope 必须显式（1 分钟）

```python
await memory.remember([Message.user("我喜欢 Python")])    # ❌ TypeError
await memory.remember([Message.user("我喜欢 Python")], scope="alice")   # ✅
```

**为什么没有默认值**：`"default"` 会让所有用户写进同一个 scope。

---

## ⚠️ 常见坑

### 坑 1：`retrieve(scopes=())` 静默返回空

**已在当前版本修复**（构造点报 `ValueError`）。

### 坑 2：`Memory.retrieve` 忘了传 `scopes`

**当前是必填参数**：不传 → `TypeError`（不是「查全部」）。

### 坑 3：`user_id` 用在 `procedural_context` 里又传一次

**当前会报错**：

```python
ProceduralContext(user_id="bob") + run(user_id="alice")
# ValueError: ProceduralContext.user_id is derived from run(user_id=...)
```

**不要传** `ProceduralContext.user_id`——它由 `run()` 注入。

---

## 📌 小结

1. **`Agent` 无状态**，所以一个实例能服务 N 个用户
2. **`user_id` 一处驱动四层**（会话 / 记忆 / procedural / 审计）
3. **隔离进 SQL**（不是取完再过滤），否则 `top_k` 被污染
4. **越权读 `session_id` 返回 `None`**，越权写**报错**（绝不覆盖）

---

## 下一课

第 10 课：**中断与恢复**——用户点了「停止」，怎么保证数据不坏。
