# 第 2 课：给它装工具

> 📁 代码：`tutorial/02-tools.py`
> ⏱ 10 分钟

## 🎯 目标

让它从「只会说话」变成「能动手」——并且**搞懂模型是怎么决定调用工具的**。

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

```python
from pathlib import Path

from sec import Agent, Settings
from sec.storage import SessionStore
from sec.tools import tool

settings = Settings.from_env(log_level="WARNING")


@tool(read_only=True)
def count_lines(path: str) -> str:
    """统计文件的行数。"""
    return str(sum(1 for _ in Path(path).open(encoding="utf-8")))


agent = Agent(
    name="inspector",
    instructions="你是代码检查助手。需要看文件时调用工具，最后用一句话汇报。",
    tools=(count_lines,),
)
store = SessionStore()
result = agent.run_sync(
    "pyproject.toml 有多少行？用 count_lines 工具查。",
    settings=settings,
    store=store,
)
print(result.final.text)
```

实测输出：

```
pyproject.toml 共 81 行。

--- 消息链 ---
  user     pyproject.toml 有多少行？用 count_lines 工具查。
  调工具 count_lines({'path': 'pyproject.toml'})
  结果   81
  assistant pyproject.toml 共 81 行。
```

---

## 🔍 逐行讲

### 代码 1：`@tool` 把普通函数变成工具

```python
@tool(read_only=True)
def count_lines(path: str) -> str:
    """统计文件的行数。"""
```

这一个装饰器做了三件事：

| 输入 | 产出 |
| --- | --- |
| 函数名 `count_lines` | `spec.name` |
| docstring | `spec.description` ← **模型靠它决定调不调** |
| 参数 `path: str` | `spec.parameters`（JSON Schema） |

**`read_only=True` 的含义**：告诉框架「这个工具不改任何东西」。影响：

| 影响 | 说明 |
| --- | --- |
| 护栏放行 | `ToolCallApproval` 的 `ReadOnlyApprovalPolicy` 不会拦它 |
| 可被 `read_only=True` 的 Agent 使用 | 见下 |

### 代码 2：`tools=(count_lines,)` —— 只加自定义的

**内置工具默认就在**，不用声明：

| 内置 7 个 | 是否默认给 |
| --- | --- |
| `read` / `ls` / `grep` / `find` | ✅ |
| `bash` / `write` / `edit` | ✅（但护栏会拦住写操作） |

```python
Agent(name="a", instructions="x")                      # 自带 7 个
Agent(name="b", instructions="x", read_only=True)      # 只给前 4 个只读
Agent(name="c", instructions="x", tools=(my_tool,))    # 7 个 + 自定义
```

**重复声明会报错**：

```python
from sec.tools.builtins import read
Agent(tools=(read,))    # ValueError: tool 'read' is already registered
```

### 代码 3：模型怎么「决定」调工具

```
① 请求里带上 tools 数组（每个工具的 name / description / parameters）
② 模型返回 finish_reason="tool_calls"
③ 框架按 name 查 registry → 执行 → 把结果作为 tool_result 加回对话
④ 再次请求模型（这次带着 tool_result）
⑤ 模型给出最终答复（finish_reason="stop"）
```

**`description` 是唯一的「使用说明」**。写得含糊（"处理数据"）模型就不会调；
写得清楚（"统计文件的行数"）它才知道什么时候用。

### 代码 4：看模型到底调了什么

```python
for message in result.messages:
    if message.role == "assistant" and message.has_tool_use():
        for use in message.tool_uses:
            print(f"调工具 {use.name}({use.arguments})")
    elif message.role == "tool_result":
        print(f"结果   {message.content[0].content}")
```

**这是排查工具问题的第一手段**：模型没调？看它是不是没理解 `description`。
调错了？看 `arguments` 对不对。

---

## ✋ 练习

### 练习 1：让模型自己选工具（2 分钟）

```python
@tool(read_only=True)
def word_count(path: str) -> str:
    """统计文件的字数。"""
    return str(len(Path(path).read_text(encoding="utf-8")))
```

加进 `tools`，然后问：**「pyproject.toml 有多少字？」**

**观察**：模型会自己选 `word_count` 而不是 `count_lines`——因为你问的是「字」。

### 练习 2：故意写坏 description（2 分钟）

把 `count_lines` 的 docstring 改成 `"""处理文件。"""`，再跑一次。

**观察**：模型可能不调工具，或者答错。**这就是 `description` 的重要性。**

---

## ⚠️ 常见坑

### 坑 1：`tool 'xxx' is already registered`

**原因**：把内置工具写进了 `tools=(...)`。

**解决**：删掉它（内置的默认就在），或改用 `read_only=True` / `builtins=False` 控制档位。

### 坑 2：模型不调用工具

| 原因 | 修法 |
| --- | --- |
| `description` 太含糊 | 写清「做什么 + 什么时候用」 |
| `instructions` 没提示要用工具 | 加一句「需要查文件时先调工具」 |
| 模型不支持 function calling | 换模型（主流模型都支持） |

### 坑 3：工具报错后 Agent 挂了

**不会挂**。工具抛异常会被包成 `is_error=True` 的 `tool_result`，模型能看到错误并自纠。

如果想让模型更聪明地纠错，在异常信息里给出**可操作的提示**：

```python
raise ValueError(f"文件不存在: {path}。可用的文件在 src/ 下")
```

---

## 📌 小结

1. **`@tool` = 函数签名 → 模型说明书**（`description` 决定调不调）
2. **内置 7 个默认就在**，`tools=` 只放自定义的
3. **`read_only=True`** 在工具层是「不改变世界」，在 Agent 层是「只给只读工具」

---

## 下一课

第 3 课：**看它怎么跑的**——trace 树告诉你每一步耗时、传了什么参数、哪一步慢了。
