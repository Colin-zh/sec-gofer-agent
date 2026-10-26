"""用量类型定义。

定义模型调用产生的 token 用量与成本，被 message、llm、observability 等模块引用，
本身不依赖任何业务模块（叶子模块）。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Usage:
    """模型调用产生的 token 用量与成本。"""

    input_tokens: int
    output_tokens: int
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float | None = None

    @property
    def total_tokens(self) -> int:
        """输入与输出 token 之和。"""
        return self.input_tokens + self.output_tokens
