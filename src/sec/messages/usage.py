"""用量类型定义。

定义模型调用产生的 token 用量与成本，被 message、llm、observability 等模块引用，
本身不依赖任何业务模块（叶子模块）。

**诚实质量原则**：字段为 `None` 表示「provider 未报告」，不推测为 0。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Usage:
    """模型调用产生的 token 用量与成本。

    字段语义：
    - `None`：provider 未报告该字段（不推测）
    - `0`：provider 明确报告为 0（如「没有缓存」）
    """

    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    reasoning_tokens: int | None = None
    cost_usd: float | None = None
    attempts: int | None = None  # 实际 provider 请求次数（None = 未报告）

    @property
    def retries(self) -> int | None:
        """重试次数 = attempts - 1；attempts 未知时 None。"""
        return None if self.attempts is None else max(0, self.attempts - 1)

    @property
    def reported(self) -> bool:
        """provider 是否明确报告了 token 用量（任一 token 字段非 None）。"""
        return any(
            field is not None
            for field in (
                self.input_tokens,
                self.output_tokens,
                self.cache_read_tokens,
                self.cache_write_tokens,
                self.reasoning_tokens,
            )
        )

    @property
    def total_tokens(self) -> int | None:
        """输入 + 输出 token；两者都未报告时返回 None（不推测）。"""
        if self.input_tokens is None and self.output_tokens is None:
            return None
        return (self.input_tokens or 0) + (self.output_tokens or 0)


@dataclass(frozen=True, slots=True)
class SessionTotals:
    """会话累计用量（跨 run 持久化，只汇总 provider 已报告字段）。"""

    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens
