# sec 教程 —— 从零到一个能上线的 Agent

> 这套教程假设你**没写过 Agent**。每课一个可跑的脚本 + 一段讲解，
> 顺序固定，不要跳——后面的课会用到前面的概念。

## 你将学到什么

```
阶段 1：能跑起来
├── 第 1 课  第一个 Agent          run_sync / Agent 名片 / result
├── 第 2 课  给它装工具            @tool / 内置工具 / read_only
└── 第 3 课  看它怎么跑的          attach(bus) / trace 树 / metrics
────────────────────────────────────────────────────────────
阶段 2：记得住
├── 第 4 课  多轮对话              session_id / store / 续跑
├── 第 5 课  长期记忆              Memory / scopes / 自动维护
├── 第 6 课  知识库                Knowledge / corpora / 幂等录入
└── 第 7 课  技能                  SKILL.md / selected_skills / load_skill
────────────────────────────────────────────────────────────
阶段 3：敢上线
├── 第 8 课  护栏                  Guardrails / 审批 / Block
├── 第 9 课  多用户                user_id 一处驱动全部隔离
└── 第 10 课 中断与恢复            cancel / CANCELLED / 续跑
────────────────────────────────────────────────────────────
阶段 4：能运维 + 能持久化
├── 第 11 课 观测与成本            metrics / tracing / model_calls
└── 第 12 课 Agent 可持久化        AgentDefinition / bindings / run_definition
────────────────────────────────────────────────────────────
阶段 5：能编排 + 能接生态
├── 第 13 课 多 Agent               as_tool（委托）/ handoffs（交接）
└── 第 14 课 接入 MCP               McpClient / list_tools / 三类失败
```

**阶段 1–2 是做 Demo，3 是上线，4 是长期运维，5 是多 Agent + 生态。**

## 前置条件

```bash
# 1. Python 3.12+
python3 --version

# 2. uv（依赖管理）
curl -LsSf https://astral.sh/uv/install.sh | sh

# 3. 进项目，装依赖
cd sec-gofer-agent
uv sync
```

### 配 API key

在项目根目录建 `.env`：

```ini
SEC_PROVIDER=openai
OPENAI_API_KEY=sk-你的密钥
OPENAI_MODEL=gpt-4o-mini
OPENAI_BASE_URL=                       # 用 OpenAI 官方就留空
```

> 用国内模型（DeepSeek / 通义 / Kimi 等）也可以，它们都兼容 OpenAI 协议：
>
> ```ini
> OPENAI_MODEL=deepseek-v4-pro
> OPENAI_BASE_URL=https://api.deepseek.com/v1
> ```

**验证**：

```bash
uv run python -c "from sec import Settings; print(Settings.from_env().openai_model)"
```

能打印出模型名就说明配好了。

## 怎么用这套教程

每一课都是这个结构：

| 部分 | 说明 |
| --- | --- |
| 🎯 **目标** | 这一课学完你能做什么 |
| 📝 **代码** | `tutorial/0X-xxx.py`，可以直接跑 |
| 🔍 **逐行讲** | 每一行为什么这么写 |
| ✋ **练习** | 改一个地方，观察变化（**别跳过**） |
| ⚠️ **常见坑** | 新手最容易踩的 |
| 📌 **小结** | 这一课要记住的 2–3 件事 |

**学习节奏建议**：先跑通 → 再读代码 → 做练习 → 读讲解。不要先读讲解。

## 跑任意一课

```bash
uv run python tutorial/01-first-agent.py
```

## 约定

| 写法 | 意思 |
| --- | --- |
| `uv run ...` | 用项目虚拟环境跑（自动，不用 activate） |
| `run_sync(...)` | **本教程默认用法**：像普通函数一样调用 |
| `await agent.run(...)` | 在 async 环境（FastAPI / Jupyter）里用 |
| `log_level="WARNING"` | 关掉框架的 INFO 日志，只看自己的输出 |

> **本教程的边界**：只讲「sec 怎么用」。
> 异步、事件循环这类 Python 基础不在这里教——需要时给一句结论（比如
> 「写脚本用 `run_sync`，写服务用 `run`」），不展开原理。

---

## 两个天天要用的快捷方式

### `Settings.from_env()` —— 配置

```python
from sec import Settings

settings = Settings.from_env()  # 从 .env / 环境变量读
settings = Settings.from_env(openai_model="gpt-4o")  # 临时覆盖（不改 .env）
```

### 存储后端：SQLite / PostgreSQL

教程**不用额外开关**，直接读 `.env` 的 `SEC_DATABASE_URL`：

```python
db_url = settings.database_url or "sqlite+aiosqlite:///:memory:"
```

| `.env` 里的 `SEC_DATABASE_URL` | 实际后端 |
| --- | --- |
| `postgresql+asyncpg://...` | **PostgreSQL**（pgvector 原生 `<=>` + HNSW） |
| 空 / 没配 | **SQLite**（内存库或本地文件，零依赖） |

**各课用的存储**：

| 课 | 存储 | 理由 |
| --- | --- | --- |
| 1-3, 7-8, 11-12 | `SessionStore()`（跟 `.env` 走） | 不涉及持久化，但保持行为一致 |
| 4 | `SessionStore("database", Database(...))` | 续跑必须有落库（PG 或 SQLite 文件） |
| 5-6, 9 | `Database(settings.database_url or :memory:)` | 记忆/知识/多用户演示 |
| 10 | `SessionStore("in_memory")` | 线程里跑，跨循环的数据库连接会拖慢中断时序 |

**两条路都实测跑通过**，代码里唯一的差别就是上面那行 `db_url`——
检索后端（FTS5+暴力 vs tsvector+pgvector）由 `Database.backend` 自动推断。

---

### `SessionStore()` —— 会话存储（第 4 课细讲）

```python
from sec.storage import SessionStore

store = SessionStore()          # 读配置（推荐）
```

不传 `backend` 时的默认规则：

| 配置 | `SessionStore()` 得到 |
| --- | --- |
| `SEC_STORAGE_BACKEND` 显式配置 | 用它 |
| 只配了 `SEC_DATABASE_URL` | `database` |
| 什么都没配 | `in_memory` |

想完全掌控就手写：

```python
store = SessionStore("in_memory")                                        # 强制内存
store = SessionStore("database", Database("sqlite+aiosqlite:///sec.db"))  # 显式数据库
```

**建表不用管**：`database` 后端首次写入前自动建缺失的表。
用 alembic 等迁移工具时传 `ensure_schema=False`。

`create_store(settings)` 是 `SessionStore.from_settings(settings)` 的旧别名，行为一致。

---

## 课程索引

| 课 | 文件 | 一句话 | 核心 API | 产出 |
| --- | --- | --- | --- | --- |
| 1 | [01-first-agent.md](01-first-agent.md) | 让模型回答一个问题 | `Agent` / `Agent.run_sync` | 能跑的脚本 |
| 2 | 02-tools.md | 让它能动手 | `@tool` / `read_only` | 能做事的 Agent |
| 3 | 03-tracing.md | 看每一步耗时和入参 | `attach(bus)` / `bus.tracing` / `bus.metrics` | 排查能力 |
| 4 | 04-session.md | 重启后接着聊 | `session_id` / `store` | 多轮对话 |
| 5 | 05-memory.md | 它记住你的偏好 | `Memory` / `scopes` | 有记忆的助手 |
| 6 | 06-knowledge.md | 喂它公司文档 | `Knowledge` / `corpora` | 能引经据典 |
| 7 | 07-skills.md | 装自己的方法包 | `SKILL.md` / `load_skill` | 可扩展能力 |
| 8 | 08-guardrails.md | 拦住危险输入与操作 | `Guardrails` / `approve` | 敢给用户用 |
| 9 | 09-multiuser.md | 一个实例服务多人 | `user_id` | 能部署 |
| 10 | 10-interrupt.md | 用户能喊停 | `cancel` / `CANCELLED` | 可控运行 |
| 11 | 11-observability.md | 知道钱花在哪 | `bus.metrics` / `result.model_calls` | 能运维 |
| 12 | 12-persistence.md | Agent 存进数据库 | `AgentDefinition` / `run_definition` | 能重启 |
| 13 | [13-orchestration.md](13-orchestration.md) | 多个 Agent 协作 | `as_tool` / `handoffs` | 能编排 |
| 14 | [14-mcp.md](14-mcp.md) | 接外部 MCP 工具（**stdio / SSE / streamable-http 三种传输**） | `McpClient.stdio/sse/http` | 能用生态 |
| 15 | [15-evaluation.md](15-evaluation.md) | 知道 Agent 有没有变差（**不需要 API key**） | `Dataset` / `evaluate` / `diff` / `HarnessBounds` | 能守住质量 |

## 每课的统一结构

参照第 1 课，每课都是：

| 部分 | 内容 |
| --- | --- |
| 🎯 **目标** | 这一课学完你能做什么 |
| 📝 **代码** | `tutorial/NN-xxx.py`，可以直接跑 |
| 🔍 **逐行讲** | 每一行为什么这么写 |
| ✋ **练习** | 改一个地方，观察变化（**别跳过**） |
| ⚠️ **常见坑** | 新手最容易踩的 |
| 📌 **小结** | 这一课要记住的 2–3 件事 |

## 边界说明

**这套教程只讲「sec 怎么用」**：

| 讲 | 不讲 |
| --- | --- |
| sec 的 API 与参数 | Python 异步原理 |
| 为什么这么设计（方案对比） | asyncio 事件循环机制 |
| 踩过的坑 | 协程调度、GIL |
| 什么时候用哪个 API | Pydantic / JSON Schema 规范 |

需要时给**结论**，不展开原理：

> 「写脚本用 `run_sync`，写服务用 `run`」
> 「`read_only=True` 只给只读工具，默认给全部 7 个」

## 每课的依赖

```
1 ──→ 2 ──→ 3
 │     │
 └─────┴──→ 4 ──→ 5 ──→ 6
                    │     │
                    └──→ 7
                          
8 ← 需要 1（Agent）+ 2（工具）
9 ← 需要 4（会话）+ 5（记忆）
10 ← 需要 4（会话）
11 ← 需要 1（run）+ 3（tracing 基础）
12 ← 需要 1（Agent）+ 2（工具）+ 9（多用户）
```

**第 1–3 课必须先看完**，后面每课都会用到。
