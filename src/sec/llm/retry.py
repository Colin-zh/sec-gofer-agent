"""Provider 重试：指数退避 + jitter + 遵循 Retry-After。

只有 `RetryableProviderError` 会被重试；其他异常立即抛出。
SDK 内置重试关闭（`max_retries=0`），由这里统一控制并计数 attempts。
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable

from sec.exceptions.errors import RetryableProviderError


def retry_delay_seconds(
    base_delay_seconds: float,
    max_delay_seconds: float,
    *,
    failed_attempt: int,
    retry_after_seconds: float | None = None,
) -> float:
    """指数退避抖动，并在上限内遵循服务端建议。"""
    delay_cap = base_delay_seconds
    for _ in range(max(0, failed_attempt - 1)):
        delay_cap = min(max_delay_seconds, delay_cap * 2)
        if delay_cap >= max_delay_seconds:
            break
    delay = random.uniform(0.0, delay_cap)
    if retry_after_seconds is not None:
        delay = max(delay, retry_after_seconds)
    return min(max_delay_seconds, delay)


async def retry_call[T](
    operation: Callable[[], Awaitable[T]],
    *,
    classify: Callable[[Exception], RetryableProviderError | None],
    max_retries: int,
    base_delay_seconds: float = 0.5,
    max_delay_seconds: float = 8.0,
) -> tuple[T, int]:
    """执行 operation，仅对可重试错误重试；返回 (结果, 实际 attempts)。

    `classify` 把厂商异常映射为 `RetryableProviderError`（返回 None = 不重试）。
    """
    attempts = 0
    while True:
        attempts += 1
        try:
            return await operation(), attempts
        except Exception as exc:
            err = classify(exc)
            if err is None or attempts > max_retries:
                raise (err or exc) from exc
            await asyncio.sleep(
                retry_delay_seconds(
                    base_delay_seconds,
                    max_delay_seconds,
                    failed_attempt=attempts,
                    retry_after_seconds=err.retry_after_seconds,
                )
            )
