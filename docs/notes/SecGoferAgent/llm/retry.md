---
tags: [llm, design, retry]
所属模块: src/sec/llm/retry.py
---

# Provider 重试设计

> 对应源码：`src/sec/llm/retry.py`。

## 职责（先看这个）

**统一 Provider 重试**：关闭 SDK 内置重试（`max_retries=0`），由这里显式控制「重试次数、退避策略、attempts 计数」。

```python
response, attempts = await retry_call(
    lambda: client.chat.completions.create(**kwargs),
    classify=_classify_openai_error,
    max_retries=self._max_retries,
)
# attempts = 1 → 一次成功；3 → 重试了 2 次
```

## 核心抽象（重点代码 + 说明）

```python
def retry_delay_seconds(base_delay_seconds, max_delay_seconds, *, failed_attempt,
                        retry_after_seconds=None) -> float:
    """指数退避 + jitter，遵循服务端 Retry-After。"""

async def retry_call[T](
    operation: Callable[[], Awaitable[T]],
    *,
    classify: Callable[[Exception], RetryableProviderError | None],
    max_retries: int,
    base_delay_seconds: float = 0.5,
    max_delay_seconds: float = 8.0,
) -> tuple[T, int]:
    """执行 operation，仅对可重试错误重试；返回 (结果, attempts)。"""
```

- `classify`：把厂商 SDK 异常映射为 `RetryableProviderError`（返回 `None` = 不重试，立即抛）。
- `attempts`：实际请求次数，写进 `Usage.attempts`（`retries = attempts - 1`）。

## 关键决策（含方案对比）

### 决策 1：关闭 SDK 内置重试，自己显式重试

| 方案 | 优点 | 缺点 |
| --- | --- | --- |
| SDK 内置重试（`max_retries=3`） | 零代码 | **看不见 attempts / 控制不了策略** |
| **显式重试（`max_retries=0` + 本模块）** | attempts 可观测、策略可控、对齐 sec-main | 需自己实现退避 |
| hook httpx 计数 | 能看到真实请求数 | 依赖 SDK 私有结构，脆弱 |

**选显式重试**：观测的前提是「数据可见」，SDK 内部重试对可观测性是黑盒。

### 决策 2：指数退避 + jitter + Retry-After

```text
delay = random.uniform(0, min(max_delay, base * 2^(attempt-1)))
delay = max(delay, Retry-After)    # 服务端建议优先
delay = min(delay, max_delay)
```

- **jitter**：避免大量客户端同时重试造成「惊群」。
- **Retry-After**：尊重服务端（429 常见）的明确建议。

### 决策 3：只重试「建连阶段」，流式读取阶段不重试

| 阶段 | 可重试 | 原因 |
| --- | --- | --- |
| `create()` / `messages.stream().__aenter__()` | ✅ | 尚未产生任何 token |
| 已开始流式读取 | ❌ | 重试会让用户看到重复 token |

- OpenAI：`chat.completions.create()` 即可重试（返回流对象）。
- Anthropic：`messages.stream()` 是 async context manager，需手动 `__aenter__()` 以隔离「建连」与「读取」。

## 参考分析（只引开源框架）

| 框架 | 借鉴点 |
| --- | --- |
| **OpenAI SDK** | 内置重试（指数退避 + Retry-After），但 attempts 不可见 |
| **sec-main** | `max_retries=0` + `retry_delay_seconds`（jitter + Retry-After）+ `Budget` 决策 |
| **Tenacity / backoff** | 通用重试装饰器的退避算法 |

## 对应实现

> `src/sec/llm/retry.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 16 | `def retry_delay_seconds` | 指数退避抖动，并在上限内遵循服务端建议。 |
| 35 | `async def retry_call` | 执行 operation，仅对可重试错误重试；返回 (结果, 实际 attempts)。 |

## 相关

- [[base]]（ModelProvider 协议）
- [[openai_provider]] / [[anthropic_provider]]（使用本模块）
- [[usage]]（`Usage.attempts` / `retries`）
- [[模型总览]]（导航）
