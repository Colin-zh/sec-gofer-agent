"""一次评估的 token 计量（contextvar，不污染指标实例）。

为什么需要它：指标里的模型调用分散在两条路径上——

- `sec.evaluation.metrics._llm.ask()`（生成型：拆 claim / 提实体 / 反推问题）
- `Judge._ask()`（判定型 / 分类器：`LLMJudge` 内部调 provider）

只在一处计量就会漏。`evaluate()` 每个样本前 reset、跑完读一次，
两条路径都往同一个 contextvar 里累加。

用 contextvar 而不是实例属性：指标/分类器实例跨样本复用，并发下实例属性会算串。
"""

from __future__ import annotations

import typing as t
from contextvars import ContextVar

if t.TYPE_CHECKING:
    from sec.messages.message import Usage

__all__ = ["add_usage", "cached_response", "metered_tokens", "reset_token_meter"]

#: 命中缓存的标记（`CachedProvider` 会写进 `metadata`）。
_CACHE_HIT_FLAG = "sec.cache_hit"


def cached_response(response: t.Any) -> bool:
    """这次响应是不是缓存命中（命中 = 没有真实调用、没有花费）。"""
    metadata = getattr(response, "metadata", None) or {}
    return bool(metadata.get(_CACHE_HIT_FLAG))


_TOKENS: ContextVar[int] = ContextVar("sec_eval_tokens", default=0)


def reset_token_meter() -> None:
    """开一条新样本的计量（`evaluate()` 在评每个样本前调用）。"""
    _TOKENS.set(0)


def metered_tokens() -> int:
    """本样本到目前为止消耗的 token 数（输入 + 输出）。"""
    return _TOKENS.get()


def add_usage(usage: Usage | None) -> None:
    """把一次模型调用的用量记进来（`usage=None` 时什么都不做）。"""
    if usage is None:
        return
    _TOKENS.set(_TOKENS.get() + (usage.input_tokens or 0) + (usage.output_tokens or 0))
