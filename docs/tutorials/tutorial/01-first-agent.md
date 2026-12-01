# 第 1 课：第一个 Agent

> 📁 代码：`tutorial/01-first-agent.py`
> ⏱ 5 分钟

## 🎯 目标

让一个 AI 回答你一个问题，并且**搞懂这 5 行代码分别在干什么**。

学完你能：
- 独立跑起第一个 Agent
- 说清 `Settings` / `Agent` / `result` 各是什么
- 知道改哪里能让它换个性格

---

## 前置条件

```bash
# 1. Python 3.12+
python3 --version

# 2. uv（依赖管理）
curl -LsSf https://astral.sh/uv/install.sh | sh

# 3. 进项目，装依赖
cd sec-gofer-agent
uv sync

# 4. 复制 `.env.example` 为 `.env`（.env 已在 .gitignore，不会提交）
cp .env.example .env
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

---

## 🔀 存储后端

本课不涉及持久化，但 `store` 仍按 `.env` 走（`SessionStore()` 自动读配置）：

| `.env` 里的 `SEC_DATABASE_URL` | 实际后端 |
| --- | --- |
| `postgresql+asyncpg://...` | PostgreSQL（会话会落库） |
| 空 / 没配 | 内存（跑完即丢） |

下一课（第 4 课）细讲存储；这里只是把 `store` 显式建出来，不让它隐式创建。

---

## 📝 代码

支持两种运行方式：同步（`run_sync`）和异步（`run`）。

### 同步（`run_sync`）

适合在脚本、CLI 或同步环境中使用。

```python
# cp .env.example .env

from sec import Agent, Settings
from sec.storage import SessionStore

settings = Settings.from_env(log_level="WARNING")
store = SessionStore()   # 跟 .env 走（配了 SQLite/PG 就落库）

helper = Agent(
    name="helper",
    instructions="你是一个友好的助手。回答简洁，不超过两句话。",
    read_only=True,  # 纯对话：只给只读工具（第 2 课再讲）
)

result = helper.run_sync("用一句话介绍你自己", settings=settings, store=store)
print(result.final.text if result.final else "（模型没返回内容）")
```

跑：

```bash
uv run python tutorial/01-first-agent.py
```

输出：

```
我是一个友好、简洁的AI助手，随时帮你解答问题。
```

### 异步（`run`）

适合在异步环境中使用，例如 FastAPI 的 `async def` 端点或 Jupyter notebook。

```python
result = await agent.run("用一句话介绍你自己", settings=settings)
```

**怎么选**：

| 你在写什么 | 用哪个 |
| --- | --- |
| 脚本、CLI、定时任务、Flask/Django 视图 | **`run_sync`** |
| FastAPI / aiohttp 的 `async def` 端点 | **`run`**（`await`） |
| Jupyter notebook | **`run`**（`await`） |

选错了会有明确报错，不会静默出错：

```
RuntimeError: run_sync() cannot be called from a running event loop;
use `await agent.run(...)` instead
```

---

## 🔍 逐行讲

### 代码 1：`Settings` —— 环境配置

```python
settings = Settings.from_env(log_level="WARNING")
```

`from_env()` 读取 `.env` 文件，把 API key、模型名装进来：

| 来源 | 优先级 |
| --- | --- |
| 你传的参数（`log_level="WARNING"`） | 最高 |
| `.env` 文件 | 中 |
| 环境变量 | 中 |
| 内置默认值 | 最低 |

`log_level="WARNING"` 是为了关掉框架的 INFO 日志。不加这行你会看到一堆 JSON：

```
{"ts": "2026-11-05T21:39:23", "level": "INFO", "logger": "sec.hooks", "msg": "agent_start", ...}
{"ts": "2026-11-05T21:39:25", "level": "INFO", "logger": "sec.hooks", "msg": "model_call", ...}
```

**那些日志不是报错**，是观测数据（第 3 课和第 10 课会教你怎么用）。

### 代码 2：`Agent` —— 一张名片

```python
agent = Agent(
    name="helper",
    instructions="你是一个友好的助手。回答简洁，不超过两句话。",
)
```

`Agent` 只装 **"我是谁"** 这类纯声明：

| 字段 | 作用 | 本课用了吗 |
| --- | --- | --- |
| `name` | 唯一标识（多 Agent 时用来区分、日志里会显示） | ✅ |
| `instructions` | 系统提示词 = 它的性格和规则 | ✅ |
| `description` | 一句话能力描述（给别人看，多 Agent 协作时用） | |
| `tools` | 它能用的工具（第 2 课） | |
| `handoffs` | 它能转交给谁（多 Agent，暂未实现） | |
| `read_only` | `True` 只给只读工具（默认 `False` = 全部 7 个） | ✅ |

**注意 `Agent` 里没有 `model`、没有 `memory`、没有 `max_steps`**。

因为这些都是"怎么跑"，不是"我是谁"：

```python
# ✅ 同一个 Agent，换套 Settings 就能换模型
agent.run_sync("问题1", settings=cheap_settings)  # 便宜模型
agent.run_sync("问题2", settings=strong_settings)  # 强模型
```

**这是本项目最重要的设计**：名片和运行时分开。第 8 课你会看到它的好处（一个 Agent 服务 500 个用户）。

### 代码 3：`run_sync()` —— 跑一次

```python
result = agent.run_sync("用一句话介绍你自己", settings=settings)
```

参数顺序：**任务在前，配置在后**。

```python
agent.run_sync(
    "你的问题",  # ← 必填，位置参数
    settings=settings,  # ← 必填，关键字参数
)
```

两个必填，其余都有默认值。常用的还有：

| 参数 | 用途 | 哪一课 |
| --- | --- | --- |
| `store=` | 会话存储（**续跑必须自己传**） | 第 4 课 |
| `session_id=` | 接着上次的对话 | 第 4 课 |
| `memory=` | 给它记忆 | 第 5 课 |
| `bus=` | 挂观测 | 第 3 课 |
| `user_id=` | 多用户隔离 | 第 8 课 |
| `corpora=` | 只在哪些知识库/语料库里检索 | 第 6 课 |
| `cancel=` | 中断 | 第 9 课 |

### 代码 4：`result` —— 里面有什么

```python
print(result.final.text if result.final else "（模型没返回内容）")
```

`result` 是一次运行的完整结果：

| 属性 | 是什么 | 本课 |
| --- | --- | --- |
| `result.final` | 最后一条 assistant 消息（**可能为 `None`**） | ✅ |
| `result.final.text` | 那段文本 | ✅ |
| `result.messages` | 整条对话（user + assistant + 工具结果） | |
| `result.session_id` | 会话 id（续跑用） | 第 4 课 |
| `result.session_totals` | 这次花了多少 token / 多少钱 | 第 10 课 |
| `result.model_calls` | 每次模型调用的明细 | 第 10 课 |
| `result.cancelled` | 是不是被中断了 | 第 9 课 |

**`result.final` 可能是 `None`**（模型什么都没返回、或者被中断）。
所以生产代码要写判空——这就是"能跑"和"不出错"的差别。

---

## ✋ 练习

### 练习 1：换个性格（1 分钟）

把 `instructions` 改成：

```python
instructions = ("你是一个毒舌的评论家。回答不超过两句话，一定要挑刺。",)
```

再跑一次。同样的任务，性格完全不同。

**这说明**：`instructions` 就是这个人格的全部。

### 练习 2：换个模型（2 分钟）

```python
# 用更贵的模型跑同一个问题
strong = Settings.from_env(log_level="WARNING", openai_model="gpt-4o")
result = agent.run_sync("用一句话介绍你自己", settings=strong)
```

**观察**：`Agent` 一个字没改。这就是"名片与运行时分离"。

### 练习 3：看看完整的对话结构（3 分钟）

```python
for i, message in enumerate(result.messages):
    print(f"[{i}] {message.role}: {message.text[:50]}")
```

你会看到两条：

```
[0] user: 用一句话介绍你自己
[1] assistant: 我是一个友好、简洁的AI助手...
```

**这就是 Agent 的全部**——一个 `user` 消息进去，一个 `assistant` 消息出来。
第 2 课你会看到中间多出 `tool_use` 和 `tool_result`。

---

## ⚠️ 常见坑

### 坑 1：`openai.AuthenticationError`

```
Error code: 401 - {'error': {'message': 'Incorrect API key provided'}}
```

**原因**：`.env` 里的 `OPENAI_API_KEY` 没配 / 配错 / 有多余空格。

**检查**：

```bash
uv run python -c "from sec import Settings; s = Settings.from_env(); print(repr(s.openai_api_key[:8]))"
```

### 坑 2：模型名不对（报错因服务商而异）

| 服务商 | 报错 |
| --- | --- |
| OpenAI 官方 | `openai.NotFoundError: The model 'xxx' does not exist` (404) |
| DeepSeek | `openai.BadRequestError: 400 - The supported API model names are ...` |
| 多数兼容服务 | 类似 400，通常会在 message 里列出可用模型名 |

**原因**：模型名和 `OPENAI_BASE_URL` 没配套。

**检查**：

```bash
uv run python -c "from sec import Settings; s = Settings.from_env(); print(s.openai_model, s.openai_base_url)"
```

必须**配套**：

| 服务 | `OPENAI_BASE_URL` | `OPENAI_MODEL` 例子 |
| --- | --- | --- |
| OpenAI 官方 | 留空 | `gpt-4o-mini` |
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` |
| 通义千问 | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` |
| 本地 Ollama | `http://localhost:11434/v1` | `qwen2.5` |

**提示**：DeepSeek 的 400 报错会直接列出它支持的模型名，照着改就行。

### 坑 3：`RuntimeError: ... running event loop`

**原因**：在 `async def` 里用了 `run_sync`。

**解决**：改成 `await agent.run(...)`，或者把函数改成普通 `def`。

### 坑 4：输出一堆 JSON 日志，看不到自己的 `print`

**原因**：没加 `log_level="WARNING"`。

**解决**：

```python
settings = Settings.from_env(log_level="WARNING")
```

或者 `.env` 里加 `SEC_LOG_LEVEL=WARNING`。

---

## 📌 小结

这一课记住三件事：

1. **`Agent` = 名片，只装"我是谁"**。模型、记忆、上限都在 `run_sync()` 的参数里。
2. **两个必填**：任务（位置参数）+ `settings`（关键字参数）。
3. **`result.final` 可能是 `None`**，生产代码要判空。

---

## 🔮 一点预告：这张名片可以存进数据库

`Agent` 是**纯声明**（没有连接、没有函数引用），所以它能被序列化：

```python
agent = Agent(name="helper", instructions="...", read_only=True)
# 这一整个对象描述的东西，本质上就是几个字符串
```

这正是「服务重启后 Agent 不丢」的基础。后面第 11 课会讲 `AgentDefinition`——
它把名字、指令、工具绑定、技能绑定、知识库绑定全部做成可存 DB 的纯数据，
并且从 DB 读回来之后能一路跑到结果。

**现在不用管它**，先把「Agent 是什么」弄清楚。

---

## 📎 附：我该用 `run_sync` 还是 `run`？

一句话：**写脚本用 `run_sync`，写服务用 `run`**。

不确定就先用 `run_sync`——报错会明确告诉你该换成 `await`。

---

## 下一课

第 2 课：**给它装工具**——从"只会说话"到"能读文件、能算数"。

关键问题会在那一课揭晓：**模型怎么知道该调哪个工具？**
