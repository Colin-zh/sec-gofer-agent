# 第 5 课：长期记忆

> 📁 代码：`tutorial/05-memory.py`
> ⏱ 15 分钟
> 前提：`.env` 里配好 `EMBEDDING_*`（向量模型）

## 🎯 目标

让它记住**跨会话的事实**——用户偏好、项目约定——而不是只记住这次对话。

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
from sec import Agent, Message, Settings
from sec.cognition import Cognition
from sec.llm import OpenAICompatibleEmbedder, OpenAIProvider
from sec.storage import Database

settings = Settings.from_env(log_level="WARNING")
# 存储直接用 .env 的 SEC_DATABASE_URL；没配就退回内存 SQLite
db_url = settings.database_url or "sqlite+aiosqlite:///:memory:"
db = Database(db_url)
await db.create_tables()

provider = OpenAIProvider(
    api_key=settings.openai_api_key or "",
    model=settings.openai_model,
    base_url=settings.openai_base_url,
)
embedder = OpenAICompatibleEmbedder.from_settings(settings)

cognition = Cognition.build(embedder, db, provider)

# 写：从对话提取事实（scope = 谁的记忆）
#   先清掉上次跑留下的数据，让输出可复现（生产里用 scope=user_id 做隔离/注销）
await cognition.clear(scopes=("alice", "bob"))
await cognition.remember([Message.user("我喜欢简洁的回答，不要客套话。")], scope="alice")
await cognition.remember([Message.user("我的项目用 PostgreSQL。")], scope="alice")

# 读：只在 alice 的记忆里查
#   use_gate=False：跳过 LLM 门控（教程要确定性；生产一般开着）
bundle = await cognition.retrieve("数据库用什么", top_k=3, scopes=("alice",), use_gate=False)
for hit in bundle.semantic_memories:
    print(f"[{hit.score:.2f}] {hit.entry.content}")

# 隔离：bob 查不到 alice 的
other = await cognition.retrieve("数据库用什么", top_k=3, scopes=("bob",), use_gate=False)
print(f"bob 查到：{len(other.semantic_memories)} 条（应为 0）")
```

实测（`.env` 指向 PostgreSQL 时）：

```text
--- alice 查到的证据 ---
  [0.03] 用户的项目使用 PostgreSQL
  [0.03] 用户喜欢简洁的回答，不要客套话
  （状态：ok）

--- bob 查（应为空）：0 条 ---

--- Agent 回答 ---
PostgreSQL。
```

（提取器是 LLM，措辞每次略有差异——「喜欢」/「偏好」、句号有无；条数和隔离结果稳定。）

**注意模型的改写**：你说「我的项目用 PostgreSQL」，存下来的是「**用户的项目**使用 PostgreSQL」
——提取器会把第一人称改成自包含的陈述。

**为什么要 `clear`**：记忆是持久化的，不清就会累积（第二次跑变 4 条）。
教程要可复现，所以每次从零开始；生产里清理对应「用户注销」场景。

---


### 代码 0：为什么记忆分成四类（CoALA）

CoALA（Cognitive Architectures for Language Agents）把 Agent 拆成
**记忆模块 + 动作空间 + 决策循环**。记忆之所以分四类，不是因为概念好听，
而是**生命周期和检索方式完全不同**：

| | 存什么 | 谁写 | 怎么读 | 什么时候失效 |
| --- | --- | --- | --- | --- |
| **Working**（本次对话） | 当前 run 的消息树 | 对话本身 | 全量（超窗时压缩） | run 结束 |
| **Episodic**（情景） | 「上次做过什么」 | `maintain()` 自动 | 按相似度 | 时间衰减 |
| **Semantic**（事实） | 「是什么」——偏好、项目、约束 | 从对话抽取 | 按相似度 | 被新事实取代 |
| **Procedural**（程序） | 「怎么做」——技能、规则、用户画像 | **人写文件** | 全量注入 | 改文件即生效 |
| **External knowledge** | 公司文档、制度、合同 | 人/系统导入 | 按语料库 + 相似度 | 版本归档 |

**在我们的实现里对应**：

| CoALA | 类 | 课程 |
| --- | --- | --- |
| Working | `ContextManager` + `Session` 消息树 | 04 |
| Semantic | `SemanticStore` | **本课** |
| Episodic | `EpisodicStore` | 本课（`maintain` 自动建索引） |
| Procedural | `Procedural`（`SKILL.md` / `USER.md` / 规则） | 07 |
| External knowledge | `Knowledge` | 06 |
| Decision Procedure | `run_loop`（turn 循环 + 工具选择） | 03 |
| Internal actions | `retrieve` / `remember` / `maintain` | 本课 |
| External actions | `Tool` | 02 |

**三个组件平级，由 `Cognition` 门面组合**：

```text
cognition/
├── api.py          ← Cognition：唯一知道怎么组合三者（跨源融合检索）
├── memory/         ← 事实记忆（semantic + episodic）：写、冲突、维护
├── knowledge/      ← 外部语料：摄入、版本、归档
└── procedural/     ← 程序记忆：技能 / 用户画像 / 执行规则
```

`Memory` **不认识** `Knowledge` 和 `Procedural`——那样会造成同级组件互相依赖。
融合检索是门面的职责。

### 代码 0.5：CRUD 全表

记忆类组件，每一种的增删改查入口：

| 类型 | Create | Read | Update | Delete |
| --- | --- | --- | --- | --- |
| **Working** | `run(task)` | `result.messages` / `session.history()` | `ContextManager` 压缩 | `store.delete(session_id, version)` |
| **Semantic** | `remember(msgs, scope=)` | `retrieve(..., scopes=)` | **自动**：`supersede` / `upgrade`（见代码 2.6） | `clear(scopes=)` |
| **Episodic** | `maintain(session, store, scope=)` 自动 | `retrieve(...)` | 重建索引（重跑 `maintain`） | `clear(scopes=)` |
| **Procedural** | 加文件（`SKILL.md` / `USER.md`） | `Procedural.load(context)` | 改文件（热更新） / `maintain` | 删文件 |
| **Knowledge** | `Knowledge.ingest(doc)` | `retrieve(..., corpora=)` | 重新 `ingest`（按 `content_hash` 幂等） | `Knowledge.archive(...)` |

**注意两处不对称**（不是遗漏）：

- **Semantic 没有显式 `update`**：改口由冲突解决自动处理（`supersede` 软失效 + 取代链），
  删了那条旧记录就无法回答「为什么它现在不知道 X」
- **Procedural 的 Update 是「改文件」**：技能/规则的权威来源在文件系统，不在数据库

### 代码 1：`Cognition` 需要三样东西

```python
cognition = Cognition.build(embedder, db, provider)   # 后端按 db 的 URL 自动推断
```

| 依赖 | 用途 |
| --- | --- |
| `embedder` | 把文本变成向量（检索用） |
| `db` | 存向量 + BM25 索引 |
| `provider` | 提取事实（调 LLM）+ 检索门控 |
| `backend` | 检索实现：`"sqlite"` 暴力余弦 / `"postgres"` pgvector |

`Cognition.build(...)` 内部建 `Memory`；也可以显式组合（推荐，看得到边界）：

```python
cognition = Cognition(
    memory=Memory(embedder, db, provider),
    knowledge=kb,        # 可选：第 6 课
    procedural=store,    # 可选：第 7 课
)
cognition.retrieve(...)   # 三源融合
cognition.memory          # 只要事实记忆
```


**三个可选源**（都由门面组合，`Memory` 本身只认自己的两个 store）：

```python
Cognition(memory=Memory(...))                              # 只有事实记忆
Cognition(memory=Memory(...), knowledge=kb)                # + 知识库
Cognition(memory=Memory(...), procedural=store)            # + 规则/技能
```

### 代码 2：`remember` —— 写方向

```python
await cognition.clear(scopes=("alice",))        # 测试/教程：从零开始
await cognition.remember([Message.user("我喜欢简洁的回答")], scope="alice")
```

内部流程（4 步，LLM 抽取是第一步）：

```
① LLM 抽取      → MemoryEntry(content="用户偏好简洁的回答", type="preference", subject="用户")
② 找相关        → 同 subject + 同 type 的已有记忆
③ 门控 + 冲突   → 要不要写？冲突了怎么办？
④ 写入          → 向量 + BM25（同一事务）
```

**`scope` 必填**——多租户下默认值 `"default"` 会让所有用户写进同一个 scope。


### 代码 2.5：门控（gate）—— 为什么「库里明明有，状态却是 empty」

`retrieve()` 默认会先问一次模型：**这句话需不需要翻记忆？**

```python
decision = await self._gate.decide(query, context=context)
if not decision.retrieve:
    return EvidenceBundle(status="empty")     # 直接返回，没查库
```

所以 `empty` 的意思是「**按判断不需要证据**」，不是「查了没结果」（那是 `failed`）。

**它判断的依据只有对话上下文**——它不看库里有什么。实测：

| 场景 | 判定 |
| --- | --- |
| 上文刚说过「我的项目用 PostgreSQL」，再问「数据库用什么」 | **false**（上下文已够答） |
| 上文只是寒暄，然后问「数据库用什么」 | **true**（需要长期记忆） |
| 「谢谢」 | false |

**该不该关掉它**：

| 场景 | 建议 |
| --- | --- |
| 测试 / 教程（要确定性） | `use_gate=False` |
| 用户点了「搜索历史」按钮 | `use_gate=False`（已知要查） |
| 普通对话 | 开着（省一次检索 + 避免无关记忆干扰） |

**看门控到底怎么判的**（调试用）：

```python
decision = await memory._gate.decide("数据库用什么", context=tuple(session.history()[-6:]))
print(decision)      # MemoryGateDecision(retrieve=False, query='数据库用什么')
```


### 代码 2.6：冲突怎么处理（写方向）

`remember()` 遇到「同 subject + 同 type 但内容不同」时，按三层处理：

| 层 | 判断 | 动作 |
| --- | --- | --- |
| 1. `gate.evaluate` | 内容逐字相同 | `skip`（重复） |
| | 没有相关旧记忆 | `write`（全新） |
| 2. `ConflictResolver` | 旧是**助手推断**、新是**用户明说** | `upgrade`（用户纠正 agent） |
| | 用户改口 / 新信息 | `supersede`（旧的失效） |
| 3. 额外守卫 | 旧是**用户说的**、新是**助手推断** | `skip`（推断不能覆盖事实） |

**`supersede` 是软失效**（`expire`），不删行：

```python
新记忆.supersedes = ("旧记忆id",)     # 形成取代链，可追溯
```

**为什么软失效**：能回答「为什么它现在不知道 X」；删了就查不了账。

**实测**（练习 1）：

```python
await cognition.remember([Message.user("我喜欢简洁的回答")], scope="alice")
await cognition.remember([Message.user("其实我喜欢详细的回答")], scope="alice")
# → 旧的 expire，新的 supersedes=旧 id
```

### 代码 3：`retrieve` —— 读方向

```python
bundle = await cognition.retrieve("数据库用什么", top_k=3, scopes=("alice",), use_gate=False)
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


### 代码 3.5：`score` 是什么 —— 为什么是 `[0.03]` 而不是相似度

`retrieve` 返回的 `score` **不是余弦相似度**，是 **RRF 融合分**：

```text
score = Σ 1 / (60 + rank)      # 每命中一路，累加一次
```

所以只有几个离散值：

| 命中路数 | score | 说明 |
| --- | --- | --- |
| 1 路（rank 1） | `1/61 = 0.016` | 只被向量（或只被 BM25）召回 |
| 2 路 | `2/61 = 0.033` | 向量 + 时间，或 BM25 + 向量 |
| 3 路 | `3/61 = 0.049` | 三路都排第一 |

`Retriever.hybrid` 展开成 **7 路**分支：

```text
BM25Branch（跨源共享，1 路）
VectorBranch(semantic) / VectorBranch(episodic) / VectorBranch(knowledge)
TimeBranch(semantic)   / TimeBranch(episodic)   / TimeBranch(knowledge)
```

**为什么不用原始相似度**：cosine 是 0~1（越大越好）、BM25 是 ≥0（越大越好）、
时间排序没有分数——三种量纲无法加权求和。RRF 的做法是**全部丢掉，只看名次**。

**三种证据的 score 语义完全相同**（都来自同一个融合池）：

```python
bundle.semantic_memories[0].score    # 0.049
bundle.episodic_records[0].score     # 同一个池
bundle.knowledge[0].score            # 同一个池
```

所以**可以横向比较**。但注意：排序时会乘 `source_weights`（knowledge 默认 1.5），
**只影响名次、不改 score 值**——可能出现「后面的 score 比前面高」。

### 代码 4：隔离是自动的

```python
alice = await cognition.retrieve("数据库用什么", scopes=("alice",), use_gate=False)
bob = await cognition.retrieve("数据库用什么", scopes=("bob",), use_gate=False)   # 结果为空
# bob 的结果是空的
```

**不需要你写 `WHERE`**——`scopes` 直接进 SQL。

### 代码 5：交给 Agent 用

```python
result = await agent.run(
    "我的数据库用什么？",
    settings=settings,
    cognition=cognition,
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
await cognition.remember([Message.user("我喜欢简洁的回答")], scope="alice")
await cognition.remember([Message.user("其实我喜欢详细的回答")], scope="alice")

bundle = await cognition.retrieve("喜欢什么回答", scopes=("alice",), use_gate=False)
```

**观察**：旧记忆被 `supersede`（失效），只剩新的。**这是「用户改口」的处理。**

### 练习 2：试一个「模型推断」（3 分钟）

```python
await cognition.remember(
    [Message.user("我是做后端的"), Message.assistant("那我猜你用 Java 或 Go？")],
    scope="alice",
)
```

**观察**：模型会提取「用户是后端工程师」，但**不会**把「用 Java 或 Go」当成事实
（那是助手猜测，不是用户陈述）。

### 练习 3：查不到就是查不到（2 分钟）

```python
bundle = await cognition.retrieve("量子物理", scopes=("alice",), use_gate=False)
print(bundle.status)        # "empty"
```

**注意是 `empty` 不是 `failed`**——「没命中」和「检索失败」是两件事。

---

## ⚠️ 常见坑

### 坑 1：`Cognition.build(...)` 报了 embedder 相关错误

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
