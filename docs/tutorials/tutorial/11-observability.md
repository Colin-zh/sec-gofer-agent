# 第 11 课：观测与成本

> 📁 代码：`tutorial/11-observability.py`
> ⏱ 10 分钟

## 🎯 目标

回答三个运维问题：

1. **这次为什么慢？** → trace
2. **钱花在哪？** → `model_calls` / `aux_usage`
3. **整体趋势如何？** → metrics（p50 / p90）

---

## 🔀 存储后端

本课不落库——观测数据（metrics / trace）全在内存里。

---

## 📝 代码

```python
bus = EventBus()
attach(bus)          # 一行挂上 metrics + tracing

store = SessionStore()
result = agent.run_sync(
    "用 read 看一下 pyproject.toml 有几行",
    settings=...,
    bus=bus,
)

# 成本明细
for call in result.model_calls:
    print(f"{call.kind:<20} in={call.usage.input_tokens} out={call.usage.output_tokens} {call.latency_ms:.0f}ms")

# 辅助调用单独看
print(f"辅助调用：{len(result.aux_usage)} 次")

# 会话累计
print(result.session_totals)

# 跨 run 聚合
print(bus.metrics.render_text())

# 单次时间线
print(bus.tracing.render_tree())
```

实测：

```
回答： pyproject.toml 一共 **69 行**。

--- model_calls（每次 LLM 调用）---
  chat                 deepseek-v4-pro    in=707 out=69 1530ms
  chat                 deepseek-v4-pro    in=1487 out=14 1204ms

--- 辅助调用：0 次 ---

--- 会话累计 ---
  input=2194 output=83
  cost_usd=0.0

=== 指标（跨 run）===
sec.llm.calls{kind="chat",model="deepseek-v4-pro",provider="openai"} 2
sec.llm.latency_ms{kind="chat"} count=2 avg=1367.1 p50=1500 p90=1900
sec.llm.tokens{kind="chat",type="cache_read"} 1280
sec.llm.tokens{kind="chat",type="input"} 2194
sec.llm.tokens{kind="chat",type="output"} 83
sec.tool.calls{is_error="false",tool="read"} 1
```

---

## 🔍 逐行讲

### 代码 1：`model_calls` —— 每次调用一条

```python
for call in result.model_calls:
    print(call.kind, call.model, call.usage, call.latency_ms)
```

| 字段 | 用途 |
| --- | --- |
| `kind` | 这次调用是干什么的（见下） |
| `model` | 哪个模型 |
| `usage` | token（`input` / `output` / `cache_read` / `reasoning`） |
| `latency_ms` | 耗时 |

**`kind` 的 9 种**：

| kind | 谁发起 |
| --- | --- |
| `chat` | 主对话（每 turn 至少一次） |
| `context.summarize` | 上下文压缩 |
| `memory.extract` | 记忆提取 |
| `memory.gate` | 检索门控 |
| `procedural.extract` | 技能维护 |
| `guardrails.validate` / `.suggest` | 护栏（LLM 式） |

**为什么必须分类**：一次 run 的钱可能**一半花在「判断要不要检索」上**。
不分 `kind` 就查不出来。

### 代码 2：`aux_usage` —— 只看辅助调用

```python
result.aux_usage        # model_calls 里排除 kind="chat" 的部分
```

```python
@property
def aux_usage(self) -> tuple[ModelCallRecord, ...]:
    return tuple(c for c in self.model_calls if c.kind != "chat")
```

**用途**：主对话成本 = 必然的；辅助成本 = 可优化的。

```python
main = sum(c.usage.total_tokens for c in result.model_calls if c.kind == "chat")
aux = sum(c.usage.total_tokens for c in result.aux_usage)
print(f"主对话 {main} 辅助 {aux}（{aux/(main+aux):.0%}）")
```

### 代码 3：`session_totals` —— 跨 run 累计

```python
result.session_totals     # SessionTotals(input_tokens=2194, output_tokens=83, cost_usd=0.0)
```

**从 DB 读，不是内存累计**：

```python
session_totals=await store.load_totals(session.id, user_id=user_id)
```

**为什么落库**：进程重启后还要知道「这个会话一共花了多少」。

### 代码 4：metrics 是「跨 run 聚合」

```text
sec.llm.latency_ms{kind="chat"} count=2 avg=1367.1 p50=1500 p90=1900
```

| 指标 | 含义 |
| --- | --- |
| `sec.llm.calls` | 调用次数（按 kind / model / provider 分） |
| `sec.llm.latency_ms` | 延迟分布（`count` / `avg` / `p50` / `p90`） |
| `sec.llm.tokens` | token 用量（按 type 分） |
| `sec.message.ttft_ms` | **首字延迟**（用户体验的关键） |
| `sec.tool.calls` | 工具调用（按 tool / is_error 分） |
| `sec.context.compactions` | 压缩次数 |
| `sec.loop.turns` | turn 数（按 stop_reason 分） |

**14 个指标，全部来自 hooks 事件**——没有额外打点。

### 代码 5：`p50` / `p90` 比 `avg` 有用

```
avg=1367  p50=1500  p90=1900
```

| 统计量 | 回答 |
| --- | --- |
| `avg` | 平均（被极端值拉偏） |
| `p50` | 一半请求比它快 |
| `p90` | **90% 的请求比它快** ← 用户体验的真实体感 |

**如果 p50=1.5s 但 p90=8s**：大部分很快，少数很慢（可能是长上下文）。

---

## ✋ 练习

### 练习 1：算「辅助 vs 主对话」占比（3 分钟）

开 `memory_maintenance_threshold=1`，跑一轮，然后：

```python
aux_tokens = sum(c.usage.total_tokens or 0 for c in result.aux_usage)
main_tokens = sum(c.usage.total_tokens or 0 for c in result.model_calls if c.kind == "chat")
print(f"辅助占 {aux_tokens/(aux_tokens+main_tokens):.0%}")
```

**观察**：一次带记忆维护的 run，辅助成本可能占 30–50%。

### 练习 2：找到最慢的 kind（2 分钟）

按 `latency_ms` 排序 `model_calls`。

**观察**：通常是 `chat`（模型推理），但长上下文的 `context.summarize` 也可能很慢。

### 练习 3：看 `cache_read`（2 分钟）

```python
for call in result.model_calls:
    print(call.usage.cache_read_tokens)
```

**观察**：多轮对话时 `cache_read` 会上升（provider 的 prompt cache 命中）。

---

## ⚠️ 常见坑

### 坑 1：`cost_usd` 是 0

**原因**：DeepSeek / 多数兼容服务不返回价格；框架没法算。

**解决**：自己按 `usage` × 单价算：

```python
COST_IN, COST_OUT = 0.0001, 0.0002     # 每 token 单价
cost = totals.input_tokens * COST_IN + totals.output_tokens * COST_OUT
```

### 坑 2：`ttft_ms` 是 null

**原因**：非流式响应没有「首 token」概念。

**当前**：`ttft` 挂在 `message_end` 事件上——只要 provider 流式就有。

### 坑 3：metrics 数字对不上 model_calls

**原因**：`metrics` 是**跨 run 累计**（同一个 bus），`model_calls` 是**本次 run**。

**解决**：新 bus = 新的 metrics。

---

## 📌 小结

1. **`model_calls` 按 `kind` 分类**——主对话 vs 辅助（摘要/抽取/门控/护栏）
2. **`aux_usage` 是可优化成本**（主对话是必然的）
3. **`p90` 比 `avg` 有用**（极端值才影响体验）
4. **`cost_usd` 多数服务不返回**，要自己按单价算

---

## 下一课

第 12 课：**Agent 可持久化**——把它存进数据库，服务重启后不丢。
