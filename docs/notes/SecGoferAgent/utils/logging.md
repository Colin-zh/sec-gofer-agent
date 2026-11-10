---
tags: [observability, design, logging]
所属模块: src/sec/utils/logging.py
---

# 结构化日志设计

> 对应源码：`src/sec/utils/logging.py`
>
> **位置说明**：它是「零依赖基础设施」（只依赖 `utils/redact`），从 `observability/` 移来，
> 以解除 `agent.hooks ↔ observability.metrics` 的循环依赖。。

## 职责（先看这个）

**logging = 统一结构化日志**：JSON 格式 + 上下文注入（session_id/trace_id）+ 敏感字段脱敏，贯穿各模块。横切关注点，各模块通过 `get_logger(name)` 获取带上下文的 logger。

```python
from sec.utils import get_logger, bind

logger = get_logger("runner")
bind(session_id="abc123", trace_id="trace-xyz")
logger.info("run started", extra={"max_steps": 5})
# → {"ts": "...", "level": "INFO", "logger": "sec.runner",
#    "msg": "run started", "session_id": "abc123", "trace_id": "trace-xyz"}
```

## 核心抽象（重点代码 + 说明）

### 1. contextvars 上下文（协程安全）

```python
_CTX: contextvars.ContextVar[dict[str, Any]] = contextvars.ContextVar("sec_log_ctx", default={})

def bind(**fields: Any) -> None:      # 注入 session_id/trace_id 等，协程安全
    _CTX.set({**_CTX.get(), **fields})

def unbind() -> None:                 # 清空
    _CTX.set({})
```

- 用 `contextvars` 而非全局变量：每个协程独立上下文，避免并发 run 的 session_id 串线。
- 上下文字段是 **run 级**（session_id / trace_id），整个 run 协程链共享。

### 2. 结构化 Formatter + 脱敏 Filter

```python
class JsonFormatter(logging.Formatter):
    """JSON 输出：时间 / 级别 / logger / 消息 / 上下文字段 / 异常。"""
    def format(self, record):
        payload = {"ts": ..., "level": record.levelname, "logger": record.name,
                   "msg": _redact(record.getMessage()), **_CTX.get()}
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)

class RedactFilter(logging.Filter):
    """脱敏：遮蔽密钥/PII（在 formatter 前再挡一层，双保险）。"""
    def filter(self, record):
        record.msg = _redact(record.getMessage())
        record.args = ()
        return True
```

- `_REDACT_PATTERNS` 已收敛到 `[[id|utils]]` 层：`sec/utils/redact.py`（`SECRET_RE` / `PII_RE` / `redact()`），`logging` 与 `[[builtins]]`（SecretsPresent/DetectPII）共用同一份正则，消除重复。

### 3. get_logger（幂等）+ configure

```python
def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(f"sec.{name}")
    if not logger.handlers:               # 幂等：不重复加 handler
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.addFilter(RedactFilter())
        logger.propagate = False
    return logger

def configure(level: int = logging.INFO) -> None:
    logging.getLogger("sec").setLevel(level)
```

- `get_logger` 里 `logger.setLevel(logging.NOTSET)`，级别由父级 `sec.*` 控制；
- runner 入口按 `Settings.log_level`（默认 `INFO`）调 `configure()`。

### 4. 集成点（runner 绑定 run 级上下文）

```python
# runner.run：session 创建后绑定
bus.set_context(HookContext(session=session, store=store))
bind(session_id=session.id, trace_id=bus.context.trace_id)
```

**上下文字段与业务数据的缝合**：`session_id` 来自 [[session]]，`trace_id` 来自 [[runner]] 的 run。有了它们，日志能顺着 trace_id 找到「这次 run 的完整日志 + 调用链」，顺着 entry_id 定位 session 树的具体消息。

### 5. 事件 → 日志的统一 sink（已实现）

```python
# hooks.py：EventBus.dispatch 处统一记录（白名单事件 + 字段摘要 + 递归脱敏）
_LOG_EVENTS = frozenset({"agent_start", "turn_start", "turn_end", "agent_end",
                          "tool_execution_start", "tool_execution_end", "message_end",
                          "retrieve_completed", "session_after_compact", "session_compact_failed"})

async def dispatch(self, event):
    if event.type in _LOG_EVENTS:
        _log.info(event.type, extra={"sec_fields": _event_fields(event)})
    ...
```

- 字段来自 `dataclasses.asdict(event)`，去掉 `type`/`timestamp`；
- `message_end` 的 `message` 只记摘要（role/stop_reason/blocks/usage），不记完整 content；
- 所有字符串值递归 `redact()`（工具参数里的密钥也会被遮蔽）。

- **复用已有 [[hooks]] 事件**：`agent_start`/`turn_end`/`tool_execution_end`/`retrieve_completed` 等已是现成的「日志素材」，不需要各模块再手写。
- 白名单可配：避免 `provider_stream_event` 这类高频事件刷屏。

## 关键决策（含方案对比）

### 决策 1：contextvars 上下文注入（协程安全），非全局变量

- 方案 A：全局变量存 session_id → 并发 run 串线。
- 方案 B：`contextvars.ContextVar` → 每个协程独立，run 级字段安全传播。
- **选 B**：`bind()/unbind()` 在 run 边界注入/清空，嵌套 run（subagent）自动隔离。

### 决策 2：JSON 结构化，非纯文本

- 方案 A：纯文本 `%(message)s` → 人读友好，机器难采集。
- 方案 B：JSON（ts/level/logger/msg/上下文字段）→ 便于日志采集系统（ELK/Loki）解析分析。
- **选 B**：开发期 `jq` 可读，生产期结构化采集。

### 决策 3：脱敏双层（formatter 内 + filter 前置）

- formatter 的 `_redact` 是主脱敏；`RedactFilter` 在 formatter 前再挡一层，防止 `record.args` 里的敏感内容绕过。
- 脱敏规则复用 [[builtins]] 的 DetectSecrets/DetectPII 正则，避免两处维护。

### 决策 4：`sec.*` 命名空间 + get_logger 幂等

- 所有 logger 统一 `sec.<module>` 命名空间，`configure()` 一键控制级别。
- `get_logger` 检查 `logger.handlers` 幂等（重复调用不重复加 handler），`propagate=False` 避免重复输出到 root。

### 决策 5：span_id / metrics 不在此模块

- `span_id` 属于 [[tracing]]（调用链追踪），metrics 属于 [[metrics]]——logging 只做「结构化 + 上下文 + 脱敏」，不越界。
- 上下文里预留 trace_id（由 tracing 填充），span_id 由 tracing 后置。

## 参考分析（只引开源框架）

| 框架 | 借鉴点 |
| --- | --- |
| **structlog** | 结构化日志 + 上下文绑定 |
| **python-json-logger** | JSON formatter |
| **loguru** | 简化 API（bind/level） |
| **OpenTelemetry** | trace_id/span_id 与日志关联 |

## 为什么在 `utils/` 而不是 `observability/`

| 维度 | `utils/logging.py` | `observability/metrics.py` 等 |
| --- | --- | --- |
| 依赖 | 仅 `utils/redact`（零业务依赖） | 依赖 `agent.hooks` 的事件定义 |
| 定位 | **基础设施**（谁都能用） | **事件消费者**（订阅 bus） |

放在 `observability/` 会导致循环依赖：

```
agent.hooks → from sec.observability import get_logger   （旧写法，已成环）
  → observability/__init__ → metrics
    → from sec.agent.hooks import Event      ← 回到起点 ✗
```

现在能工作只是因为 `sec/__init__.py` 的导入顺序碰巧对了——任何顺序调整都可能崩。

移到 `utils/` 后链路单向：`hooks → utils.logging → utils.redact` ✓

**`observability/__init__.py` 不再 re-export 日志组件**——日志只有 `sec.utils.logging` 一个入口
（`from sec.observability import get_logger` 已移除，避免「同一能力两个入口」）。

## 对应实现

> `src/sec/utils/logging.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 21 | `def bind` | 注入结构化上下文字段（如 session_id=..., trace_id=...），协程安全。 |
| 26 | `def unbind` | 清空上下文字段。 |
| 31 | `class JsonFormatter` | 结构化 JSON 输出：时间 / 级别 / logger / 消息 / 上下文字段 / 事件字段 / 异常。 |
| 48 | `class RedactFilter` | 脱敏过滤器：在 formatter 前遮蔽敏感字段（双保险）。 |
| 57 | `def get_logger` | 返回带结构化输出 + 脱敏的 logger（幂等，不重复加 handler）。 |
| 75 | `def configure` | 设置 sec 命名空间的日志级别（默认 INFO）。 |

## 相关

- [[hooks]]（事件源：统一日志 sink 的数据来源）
- [[tracing]]（trace_id/span_id 后置）
- [[metrics]]（指标后置）
- [[builtins]]（脱敏正则复用）
- [[runner]]（run 级上下文绑定）
- [[观测总览]]（导航）
