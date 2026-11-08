# 第 5 课：长期记忆

> 📁 代码：`tutorial/05-memory.py`
> ⏱ 15 分钟
> 前提：`.env` 里配好 `EMBEDDING_*`（向量模型）

## 🎯 目标

让它记住**跨会话的事实**——用户偏好、项目约定——而不是只记住这次对话。

---

## 📝 代码

```python
from sec import Agent, Message, Settings
from sec.cognition import Memory
from sec.llm import OpenAICompatibleEmbedder, OpenAIProvider
from sec.storage import Database

db = Database("sqlite+aiosqlite:///:memory:")
await db.create_tables()

memory = Memory(embedder, db, provider, backend="sqlite")

# 写：从对话提取事实（scope = 谁的记忆）
await memory.remember([Message.user("我喜欢简洁的回答，不要客套话。")], scope="alice")
await memory.remember([Message.user("我的项目用 PostgreSQL。")], scope="alice")

# 读：只在 alice 的记忆里查
bundle = await memory.retrieve("数据库用什么", top_k=3, scopes=("alice",))
for hit in bundle.semantic_memories:
    print(f"[{hit.score:.2f}] {hit.entry.content}")
```

实测：

```
--- alice 查到的证据 ---
  [0.03] 用户的项目使用 PostgreSQL
  [0.03] 用户偏好简洁的回答，不要客套话
  （状态：ok）

--- bob 查（应为空）：0 条 ---

--- Agent 回答 ---
PostgreSQL。
```

**注意模型的改写**：你说「我的项目用 PostgreSQL」，存下来的是「**用户的**项目使用 PostgreSQL」
——提取器会把第一人称改成自包含的陈述。

---

## 🔍 逐行讲

### 代码 1：`Memory` 需要三样东西

```python
memory = Memory(embedder, db, provider, backend="sqlite")
```

| 依赖 | 用途 |
| --- | --- |
| `embedder` | 把文本变成向量（检索用） |
| `db` | 存向量 + BM25 索引 |
| `provider` | 提取事实（调 LLM）+ 检索门控 |

**四个都可选组件**：

```python
Memory(embedder, db, provider)                      # 只有事实记忆
Memory(..., knowledge=kb)                           # + 知识库
Memory(..., procedural=store)                       # + 规则/技能
```

### 代码 2：`remember` —— 写方向

```python
await memory.remember([Message.user("我喜欢简洁的回答")], scope="alice")
```

内部流程（4 步，LLM 抽取是第一步）：

```
① LLM 抽取      → MemoryEntry(content="用户偏好简洁的回答", type="preference", subject="用户")
② 找相关        → 同 subject + 同 type 的已有记忆
③ 门控 + 冲突   → 要不要写？冲突了怎么办？
④ 写入          → 向量 + BM25（同一事务）
```

**`scope` 必填**——多租户下默认值 `"default"` 会让所有用户写进同一个 scope。

### 代码 3：`retrieve` —— 读方向

```python
bundle = await memory.retrieve("数据库用什么", top_k=3, scopes=("alice",))
```

**`scopes` 也是必填**（元组，不是字符串）：

```python
scopes=("alice",)                # WHERE scope IN ('alice')
scopes=("public", "alice")       # 公共 + 私有
scopes=()                        # ❌ ValueError（不是「查全部」）
```

**为什么 `()` 报错**：`None` 才表示「不过滤」；空元组是编程错误，且会被融合层
`gather(return_exceptions=True)` 吞掉，表现为「检索没结果」——极难排查。

**返回的 `EvidenceBundle`**：

| 字段 | 内容 |
| --- | --- |
| `status` | `ok` / `empty` / `failed` |
| `semantic_memories` | 事实记忆命中 |
| `episodic_records` | 历史片段命中 |
| `knowledge` | 知识库命中（第 6 课） |
| `refs` | 全部（按分数） |

### 代码 4：隔离是自动的

```python
alice = await memory.retrieve("数据库用什么", scopes=("alice",))
bob = await memory.retrieve("数据库用什么", scopes=("bob",))
# bob 的结果是空的
```

**不需要你写 `WHERE`**——`scopes` 直接进 SQL。

### 代码 5：交给 Agent 用

```python
result = await agent.run(
    "我的数据库用什么？",
    settings=settings,
    memory=memory,
    user_id="alice",        # ← 记忆 scope 由它派生
)
```

**`user_id` 一处驱动**：

```
user_id="alice"
  ├── 会话归属       store.load(session_id, user_id="alice")
  ├── 记忆 scope     memory.retrieve(scopes=("alice",))
  └── procedural 用户 ProceduralContext(user_id="alice")
```

---

## ✋ 练习

### 练习 1：观察「冲突检测」（3 分钟）

```python
await memory.remember([Message.user("我喜欢简洁的回答")], scope="alice")
await memory.remember([Message.user("其实我喜欢详细的回答")], scope="alice")

bundle = await memory.retrieve("喜欢什么回答", scopes=("alice",))
```

**观察**：旧记忆被 `supersede`（失效），只剩新的。**这是「用户改口」的处理。**

### 练习 2：试一个「模型推断」（3 分钟）

```python
await memory.remember(
    [Message.user("我是做后端的"), Message.assistant("那我猜你用 Java 或 Go？")],
    scope="alice",
)
```

**观察**：模型会提取「用户是后端工程师」，但**不会**把「用 Java 或 Go」当成事实
（那是助手猜测，不是用户陈述）。

### 练习 3：查不到就是查不到（2 分钟）

```python
bundle = await memory.retrieve("量子物理", scopes=("alice",))
print(bundle.status)        # "empty"
```

**注意是 `empty` 不是 `failed`**——「没命中」和「检索失败」是两件事。

---

## ⚠️ 常见坑

### 坑 1：`Memory(...)` 报了 embedder 相关错误

**原因**：`.env` 里没配 `EMBEDDING_*`。

```ini
EMBEDDING_BASE_URL=https://api.deepseek.com/v1
EMBEDDING_MODEL=        # 你的向量模型名
EMBEDDING_API_KEY=      # 可以和 OPENAI_API_KEY 不同
```

**注意**：`EMBEDDING_*` 不自动借用 `OPENAI_API_KEY`——向量服务和对话服务可以不同。

### 坑 2：`retrieve(scopes=())` 没报错但没结果

**已在当前版本修复**：`SearchFilters.__post_init__` 会在**构造点**就抛 `ValueError`。

如果你用的是旧版本，升级即可。

### 坑 3：记忆越积越多，检索变慢

**原因**：没有清理策略。

**当前**：只有 `supersede`（改口时旧记忆失效），没有时间衰减。
**后继**：可以定期重建索引 / 归档旧记忆（当前未实现）。

---

## 📌 小结

1. **`remember(scope=)` 写，`retrieve(scopes=)` 读**——两个 scope 语义不同（单值 vs 元组）
2. **`scopes=()` 报错，`scopes=None` 才是不滤**（内部用）
3. **记忆隔离自动生效**：`user_id` 一处驱动会话 + 记忆 + procedural

---

## 下一课

第 6 课：**知识库**——喂它公司文档，让它「引经据典」而不是瞎猜。
