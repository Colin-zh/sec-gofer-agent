# 第 3 课：看它怎么跑的

> 📁 代码：`tutorial/03-tracing.py`
> ⏱ 10 分钟

## 🎯 目标

让 Agent 的每一步**可见**：耗时、参数、错误、成本。

学完你能回答：「这次为什么慢？」「它到底调了什么？」「哪一步失败了？」

---

## 📝 代码

```python
from sec import Agent, EventBus, Settings
from sec.observability import attach, span
from sec.tools import tool


@tool(read_only=True)
async def scan(path: str) -> str:
    """异步工具：可以自己打 span（框架看不见的耗时）。"""
    async with span("read_source", target=path):
        text = await asyncio.to_thread(Path(path).read_text, encoding="utf-8")
    async with span("rule_scan"):
        hits = [line for line in text.splitlines() if "except:" in line]
    return f"{len(hits)} 处裸 except"


bus = EventBus()
attach(bus)                    # ← 一行挂上 metrics + tracing

agent = Agent(name="reviewer", instructions="...", tools=(scan,), read_only=True)
result = agent.run_sync("用 scan 工具看一下 src/sec/retrieval/types.py", settings=..., bus=bus)

print(bus.tracing.render_tree())
print(bus.metrics.render_text())
```

实测输出：

```
--- trace 树 ---
trace (3658ms)
└── run  3658ms
    └── turn #1  3657ms  stop=stop
        ├── chat (deepseek-v4-pro)  1535ms  in=983 out=79
        ├── scan({"path": "src/sec/retrieval/types.py"})  2ms  ok: 0 处裸 except
        │   ├── read_source  1ms
        │   └── rule_scan  0ms
        └── chat (deepseek-v4-pro)  2119ms  in=1079 out=127

--- 指标 ---
sec.llm.calls{kind="chat",model="deepseek-v4-pro",provider="openai"} 2
sec.llm.latency_ms{kind="chat"} count=2 avg=1712.5 p50=1500 p90=1900
sec.llm.tokens{kind="chat",type="input"} 2062
sec.message.ttft_ms count=1 avg=2742.1 p50=3500 p90=4700
sec.tool.calls{is_error="false",tool="scan"} 1
```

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

```
├── scan({"path": "..."})  2ms
│   ├── read_source  1ms     ← 你自己的打点
│   └── rule_scan  0ms
```

**同步工具用 `with`，异步工具用 `async with`**——同一个 API，两种语法。

### 代码 3：trace 树怎么读

```
trace (3658ms)                              ← 整个 run
└── run  3658ms
    └── turn #1  3657ms  stop=stop          ← 一轮对话（stop=正常结束）
        ├── chat (...)  1535ms  in=983 out=79    ← 第 1 次模型调用
        ├── scan({...})  2ms  ok: ...            ← 工具执行（带完整参数！）
        │   ├── read_source  1ms
        │   └── rule_scan  0ms
        └── chat (...)  2119ms  in=1079 out=127  ← 第 2 次（带工具结果）
```

**四个信息**：

| 信息 | 用途 |
| --- | --- |
| 每步耗时 | 「为什么慢」——上面 1535+2119ms 都是模型，工具只占 2ms |
| 完整参数 | 「它传了什么」——`{"path": "..."}` |
| `in= / out=` | token 消耗，第二次 `in` 变大是因为带了工具结果 |
| `stop=stop` | 结束原因（`max_steps` / `cancelled` / `blocked` 都会显示） |

### 代码 4：metrics 是「跨 run 聚合」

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

### 练习 2：加一个自己的 span（3 分钟）

在工具里加：

```python
with span("validate_input"):
    if not path.endswith(".py"):
        return "只支持 .py 文件"
```

**观察**：trace 树里多一层。**这就是「让框架看不见的工作变可见」的方式。**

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

**原因**：工具在**子进程**里跑（`isolated=True`），但事件桥没接上——这种情况我们支持（`_QueueBus`），
但如果你自己在新线程里跑，`current_bus()` 会拿不到。

**解决**：用 `with span(...)` 的地方必须在工具执行上下文内。

### 坑 3：trace 太长刷屏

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
