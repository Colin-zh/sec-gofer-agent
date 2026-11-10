---
tags: [llm, design, observability]
所属模块: src/sec/llm/calls.py
---

# 模型调用记录（call kind + on_call）

> 对应源码：`src/sec/llm/calls.py`。

## 职责（先看这个）

给「一次 LLM 调用」两个可观测的标签：

1. **用途（kind）**：这次调用是主对话、压缩摘要、记忆抽取、门控、护栏校验还是审批建议？
2. **调用记录（`ModelCallRecord`）**：provider / model / usage / latency / kind。

业务侧只负责「打标记」，provider 负责「在调用结束时上报」，两者解耦。

```python
# 业务侧：标记这段调用是干什么的
with call_kind(CallKind.MEMORY_GATE):
    response = await provider.complete([...])

# provider 侧：结束时自动上报（构造时注入的回调）
await on_call(ModelCallRecord(
    provider="openai", model="deepseek-v4-pro",
    usage=..., kind=current_call_kind(), latency_ms=1830.0,
))
```

## 核心抽象（重点代码 + 说明）

```python
class CallKind(StrEnum):
    """LLM 调用用途（命名空间式，前缀可聚合）。"""
    CHAT = "chat"
    CONTEXT_SUMMARIZE = "context.summarize"
    MEMORY_EXTRACT = "memory.extract"
    MEMORY_GATE = "memory.gate"
    PROCEDURAL_EXTRACT = "procedural.extract"
    GUARDRAILS_VALIDATE = "guardrails.validate"
    GUARDRAILS_SUGGEST = "guardrails.suggest"
    # 预留占位（调用点尚未实现）
    MEMORY_WRITE_GATE = "memory.write_gate"
    MEMORY_CONFLICT = "memory.conflict"
    LLM_ROUTE = "llm.route"

@dataclass(frozen=True, slots=True)
class ModelCallRecord:
    provider: str
    model: str
    usage: Usage
    kind: str = CallKind.CHAT
    latency_ms: float | None = None

ModelCallHook = Callable[[ModelCallRecord], Awaitable[None]]

@contextmanager
def call_kind(kind: str) -> Iterator[None]:
    """contextvar 标记（协程安全，自动复位）。"""

def current_call_kind() -> str:
    """provider 读取当前标记（默认 chat）。"""
```

### 9 个 kind 的实现状态

| kind | 调用点 | 状态 |
| --- | --- | --- |
| `chat` | `agent/loop.py`（默认，无需标记） | ✅ |
| `context.summarize` | `agent/context.py` LlmSummarizer | ✅ |
| `memory.extract` | `cognition/consolidation.py` | ✅ |
| `memory.gate` | `cognition/gate.py` | ✅ |
| `procedural.extract` | `cognition/procedural.py` | ✅ |
| `guardrails.validate` | `guardrails/builtins/llm_validator.py` | ✅ |
| `guardrails.suggest` | `guardrails/api.py` 审批建议 | ✅ |
| `memory.write_gate` | 写方向门控 LLM 化 | ⬜ 预留 |
| `memory.conflict` | 语义矛盾判定 LLM 化 | ⬜ 预留 |
| `llm.route` | 模型路由分类 | ⬜ 预留 |

## 关键决策（含方案对比）

### 决策 1：谁负责记账 —— provider 自报（H2）

| 方案 | 做法 | 问题 |
| --- | --- | --- |
| A. 各组件 `dispatch` 事件 | 6 处手动发事件 | 组件都要持 bus |
| B. 手动 `record_aux` | 6 处手动记账 | **新增调用会漏记** |
| C. `MeteredProvider` 包装 | 外面套一层计量类 | **与 Router 争「provider 代理」位置** |
| **H2. provider 持 `on_call` 回调** | 内建上报，业务只标 kind | — |

**选 H2**：`ModelProvider` 协议只应有一个「代理者」（Router）。计量用「构造参数 + 回调」实现，不引入第二个代理层，Router 怎么组合都不会打架。

### 决策 2：kind 用 contextvar，而不是参数传递

provider 不知道自己在被谁用（它只管协议转换）。若把 kind 作为 `complete(kind=...)` 参数，会污染 `ModelProvider` 协议（观测关注点侵入业务接口）。

contextvar 的价值：
- **零签名改动**：6 处调用点各改 1 行；
- **协程安全**：并发 run 不会串标记；
- **自动复位**：异常路径也不会污染后续调用（`try/finally`）。

### 决策 3：回调异常不影响主流程

```python
try:
    await hook(record)
except Exception:
    get_logger(__name__).debug("model_call hook failed", exc_info=True)
```

观测是「旁路」：账没记上不该让用户的对话失败。

## 参考分析（只引开源框架）

| 框架 | 借鉴点 |
| --- | --- |
| **OTel GenAI semconv** | `gen_ai.operation.name` 区分调用用途，`gen_ai.usage.*` 作为调用属性 |
| **Langfuse / LangSmith** | 每次 LLM 调用是一条 `run`（type=llm），带 name/usage/latency |
| **pi** | `usage` entry 带 `kind`（assistant / cache_warm …），聚合在查询层 |
| **sec-main** | `model_calls` / `aux_model_calls` 分开计数 |

## 对应实现

> `src/sec/llm/calls.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 20 | `class CallKind` | LLM 调用用途（命名空间式，前缀可聚合，如 `memory.*`）。 |
| 38 | `class ModelCallRecord` | 一次完成的 LLM 调用（provider 产出，供计量/观测消费）。 |
| 56 | `def call_kind` | 标记当前上下文中的 LLM 调用用途（协程安全）。 |
| 65 | `def current_call_kind` | 读取当前调用用途（默认 `chat`）。 |

## 相关

- [[base]]（ModelProvider 协议）
- [[openai_provider]] / [[anthropic_provider]]（注入 `on_call`）
- [[metering]]（`UsageLedger` 消费 `ModelCallRecord`）
- [[hooks]]（`ModelCallEvent` 事件）
- [[usage]]（`Usage` 字段）
- [[模型总览]]（导航）
