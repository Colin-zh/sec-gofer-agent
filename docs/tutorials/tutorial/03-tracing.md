# 第 3 课：看它怎么跑的

> 📁 代码：`tutorial/03-tracing.py`
> ⏱ 10 分钟

## 🎯 目标

让 Agent 的每一步**可见**：耗时、参数、错误、成本。

学完你能回答：「这次为什么慢？」「它到底调了什么？」「哪一步失败了？」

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
from sec import Agent, EventBus, Settings
from sec.observability import attach, span
from sec.tools import tool


@tool(read_only=True)
async def scan(path: str) -> str:
    """异步工具：可以自己打 span（框架看不见的耗时）。"""
    import asyncio

    # target= 是我自己起的名字（**attrs 随便起），故意和工具参数 path 不同
    async with span("read_source", target=path):
        text = await asyncio.to_thread(Path(path).read_text, encoding="utf-8")
    async with span("rule_scan"):
        hits = [line for line in text.splitlines() if "except:" in line]
    return f"{len(hits)} 处裸 except"


bus = EventBus()
attach(bus)                    # ← 一行挂上 metrics + tracing

agent = Agent(name="reviewer", instructions="...", tools=(scan,), read_only=True)
store = SessionStore()
result = agent.run_sync(
    "用 scan 工具看一下 src/sec/retrieval/types.py",
    settings=...,
    store=store,
    bus=bus,
)

print(bus.tracing.render_tree())
print(bus.metrics.render_text())
```

实测输出：

```text
--- trace 树 ---
trace (3271ms)
└── run  3271ms
    └── turn #1  3271ms  stop=stop
        ├── chat (deepseek-v4-pro)  2170ms  in=983 out=109
        ├── scan({"path": "src/sec/retrieval/types.py"})  2ms  ok: 0 处裸 except
        │   ├── read_source  1ms  target=src/sec/retrieval/types.py
        │   └── rule_scan  0ms
        └── chat (deepseek-v4-pro)  1098ms  in=1109 out=25
--- 指标 ---
sec.llm.calls{kind="chat",model="deepseek-v4-pro",provider="openai"} 2
sec.llm.latency_ms{kind="chat"} count=2 avg=1633.9 p50=2000 p90=4700
sec.llm.tokens{kind="chat",type="cache_read"} 1920
sec.llm.tokens{kind="chat",type="input"} 2092
sec.llm.tokens{kind="chat",type="output"} 134
sec.loop.turns{stop_reason="stop"} 1
sec.message.ttfr_ms count=1 avg=1314.6 p50=1500 p90=1900
sec.message.ttft_ms count=1 avg=893.4 p50=750 p90=950
sec.tool.calls{is_error="false",tool="scan"} 1
```

**注意两行的名字不一样**：`scan(...)` 里是 `path`，`read_source` 里是 `target`。

这不是笔误——**这正是「工具参数」和「你的标签」的区别**，见下面「代码 3」。

---

## 🔍 逐行讲

### 代码 1：`attach(bus)` —— 一行挂上两个观测器

```python
bus = EventBus()
attach(bus)          # metrics + tracing 全开
```

挂上之后通过 bus 访问：

```python
bus.tracing.render_tree()     # 单次时间线
bus.metrics.render_text()     # 跨 run 聚合
```

**只想要一个**：

```python
attach(bus, tracing=None)     # 只开指标（生产：tracing 有开销）
attach(bus, metrics=None)     # 只开追踪
```

### 代码 2：`span()` —— 给框架看不见的东西打点

```python
async with span("read_source", target=path):
    text = await asyncio.to_thread(...)
```

**为什么需要**：框架只知道「`scan` 这个工具花了 2ms」，不知道里面「读文件花了 1ms，规则扫描花了 0ms」。

`span` 之后：

```text
├── scan({"path": "..."})  2ms
│   ├── read_source  1ms  target=src/sec/retrieval/types.py   ← 你自己的打点
│   └── rule_scan  0ms
```

**同步工具用 `with`，异步工具用 `async with`**——同一个 API，两种语法。

### 代码 3：`span()` 的参数

```python
def span(name: str, *, bus: EventBus | None = None, **attrs: Any) -> _Span: ...
```

只有 **2 个**真参数：

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `name` | ✅ | 树里显示的标签（**别写太长**，它占一行） |
| `bus` | ❌ | **一般不用传**——工具里调用时会自动拿到当前 run 的 bus |
| `**attrs` | ❌ | 任意键值对，渲染成 `k=v` |

**`**attrs` 没有任何约束**——键名随便起。写 `span("x", foo=1)` 等价于
`span("x", **{"foo": 1})`，树里就显示 `foo=1`。

上面树里两行的名字**故意不同**，这是本课的重点：

```text
├── scan({"path": "src/sec/retrieval/types.py"})   ← args：模型传参，名字是契约
│   └── read_source  1ms  target=src/...           ← attrs：你的标签，名字随你
```

| | tool span 的 `args` | custom span 的 `attrs` |
| --- | --- | --- |
| **名字谁定** | **工具的 `async def scan(path: str)`** | **你**（`span(..., target=path)`） |
| **能改名吗** | ❌ 改了就模型不传了（它是给模型的契约） | ✅ 随便起 |
| **值谁填** | 模型 | 你 |
| **用途** | 「模型要做什么」 | 「这一步为什么慢 / 在哪」 |

**`scan` 里的 `path` 必须是 `path`**：`@tool` 用 `inspect.signature` 生成
JSON Schema 发给模型，模型按 schema 回传 `{"path": "..."}`。你把函数参数
改成 `target`，模型就传 `target`，那就不是同一个参数了。

**`read_source` 里的 `target` 纯粹是我起的名字**——写成 `file=`、`p=`、`whatever=`
都行，树里就显示那个名字。**框架对这个键没有任何解释**，它只是原样打印。

这也意味着：**attrs 的键名只有你自己知道什么意思**。团队里约定一套
（比如统一用 `target=`）比每次乱起要好——但那是约定，不是 SDK 规则。

**惯例：记录让你能复现这一步的最小信息**：

| span | 该带什么 |
| --- | --- |
| 读文件 | `target=path`（哪个文件慢？） |
| HTTP 调用 | `url=url, status=200` |
| 数据库查询 | `table=name, rows=len(rs)` |
| 重试 | `attempt=3` |

**`bus=` 什么时候才要传**：在 `run()` 之外（比如脚本里单独试打点）。
工具 / hook 里跑的时候，`bind_bus` 已经把 bus 放进 contextvar 了。

**渲染规则**（三条，都会影响你写什么）：

| 规则 | 行为 |
| --- | --- |
| **只渲染标量** | `str` / `int` / `float` / `bool` / `None`。`dict` / `list` / 对象会跳过（压不成一行） |
| **超 60 字符截断** | 结尾加 `...`（防挤爆树状对齐） |
| **敏感键名自动脱敏** | `api_key` / `token` / `password` / `secret` 等 → `[REDACTED]` |

实测后两条：

```text
├── call_api  0ms  api_key=[REDACTED] retries=2 ok=False
├── weird  0ms  flag=True nothing=None                   ← payload={"a": 1} 被跳过
```

**想看被跳过的 dict**：从 `recorder.span` 读原始 attrs（树里只是摘要）：

```python
span_node = bus.tracing.span.children[0].children[0].children[0]
print(span_node.attrs["payload"])      # {"a": 1}
```

### 代码 4：trace 树怎么读

```text
trace (3271ms)                              ← 整个 run
└── run  3271ms
    └── turn #1  3271ms  stop=stop          ← 一轮对话（stop=正常结束）
        ├── chat (...)  2170ms  in=983 out=109      ← 第 1 次模型调用
        ├── scan({"path": "..."})  2ms  ok: ...     ← 工具执行（模型传的参数）
        │   ├── read_source  1ms  target=src/...    ← 工具内部，你自己打点
        │   └── rule_scan  0ms
        └── chat (...)  1098ms  in=1109 out=25      ← 第 2 次（带工具结果）
```

**四个信息**：

| 信息 | 用途 |
| --- | --- |
| 每步耗时 | 「为什么慢」——上面 2170+1098ms 都是模型，工具只占 2ms |
| 完整参数 | 「它传了什么」——`{"path": "..."}` |
| `in= / out=` | token 消耗，第二次 `in` 变大是因为带了工具结果 |
| `stop=stop` | 结束原因（`max_steps` / `cancelled` / `blocked` 都会显示） |

### 代码 5：metrics 是「跨 run 聚合」

```text
sec.llm.latency_ms{kind="chat"} count=2 avg=1712.5 p50=1500 p90=1900
```

| 指标 | 含义 |
| --- | --- |
| `count` | 调用次数 |
| `p50` / `p90` | 中位数 / 90 分位（比 avg 更能反映真实体验） |
| `ttft_ms` | Time To First Token（首字延迟，用户体验的关键指标） |

**trace 是「这一次」，metrics 是「所有次」**——排查慢用 trace，看趋势用 metrics。

---

## ✋ 练习

### 练习 1：找到最慢的一步（1 分钟）

跑完看 trace 树，问自己：**如果用户抱怨慢，该优化哪里？**

答案：`chat` 占 99%（1535+2119ms），工具只占 2ms。**模型慢，不是工具慢**。

### 练习 2：给 span 带 attrs（3 分钟）

给 `rule_scan` 加上文件行数和命中数：

```python
async with span("rule_scan", lines=len(text.splitlines()), hits=len(hits)):
    hits = [line for line in text.splitlines() if "except:" in line]
```

**观察**：trace 树变成

```text
│   └── rule_scan  0ms  lines=102 hits=0
```

（`lines` / `hits` 也是随便起的名，和 `target` 一样。）

**这就是 attrs 的用途：不是让树好看，而是让「下次排查」不用再改代码重跑。**

再试一次传 dict（`span("x", data={"a": 1})`）——**它不会出现**，因为压不成一行。

### 练习 3：故意让工具报错（2 分钟）

传一个不存在的路径，看 trace：

```
├── scan({"path": "nope.py"})  2ms  error: [Errno 2] No such file...
```

**注意 `error:` 前缀**——`metrics` 里也会记 `sec.tool.calls{is_error="true"}`。

---

## ⚠️ 常见坑

### 坑 1：`attach` 了但 trace 是空的

**原因**：没把 `bus` 传给 `run()`。

```python
attach(bus)                       # ❌ 没传 bus
result = agent.run_sync(...)

attach(bus)                       # ✅
result = agent.run_sync(..., bus=bus)
```

### 坑 2：`span()` 没出现在树里

| 原因 | 修法 |
| --- | --- |
| 不在 `run()` 内（脚本里裸调用） | 传 `bus=bus`，或包在 `run()` 里 |
| 在**自己新起的线程**里跑 | `bind_bus` 的 contextvar 不会跨线程继承 → 显式传 `bus=` |

**注意**：`isolated=True` 的工具（子进程）里打点，事件会通过队列桥回主进程——这是支持的。

### 坑 3：`span("x", data={...})` 的 attrs 不显示

**不是 bug**：树只渲染标量（`str` / `int` / `float` / `bool` / `None`）。
`dict` / `list` / 自定义对象压不成一行，会跳过。

**解决**：把关心的字段拆成标量（`rows=len(rs)` 而不是 `rs=rs`）；
真要整块数据就 `logger.debug(...)`，trace 只留摘要。

### 坑 4：trace 太长刷屏

**原因**：`attach(bus)` 会记录**每个 span**，包括已有 46 个事件。

**解决**：

```python
attach(bus, tracing=None)     # 只开 metrics
```

或者用 `TraceRecorder(capture_args=False)` 不记参数（更短）。

---

## 📌 小结

1. **`attach(bus)` 是一行开关**（不同时开：传 `metrics=None` / `tracing=None`）
2. **`span()` 让框架看不见的工作可见**（同步 `with`，异步 `async with`）
3. **trace 看单次，metrics 看趋势**；`p50/p90` 比 `avg` 更有用

---

## 下一课

第 4 课：**多轮对话**——`session_id` 就是断点，但前提是你自己持有 `store`。
