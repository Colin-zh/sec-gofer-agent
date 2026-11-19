"""LLM judge 共用工具（私有，跨指标复用）。

- `ask`：一次 judge 调用，用 `CallKind.EVALUATION_JUDGE` 记账
- `parse_json` / `clip`：已上移到通用包 `sec.prompt`（这里 re-export，兼容旧 import）
- `bigram_coverage` / `cosine`：AnswerRelevancy 的相似度计算
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sec.llm.calls import CallKind, call_kind
from sec.messages.message import Message
from sec.prompt._util import clip, parse_json
from sec.utils.meter import add_usage, cached_response, metered_tokens, reset_token_meter

if TYPE_CHECKING:
    from sec.llm.base import ModelProvider

__all__ = [
    "ask",
    "bigram_coverage",
    "clip",
    "cosine",
    "metered_tokens",
    "parse_json",
    "reset_token_meter",
]


async def ask(provider: ModelProvider, prompt: str) -> str:
    """一次 judge 调用（带 `CallKind` 标记，评估开销与 Agent 开销分开统计）。"""
    with call_kind(CallKind.EVALUATION_JUDGE):
        response = await provider.complete([Message.user(prompt)])
    # 命中缓存没有真实调用：即便某个后端漏清 usage，也不该计进花费
    add_usage(None if cached_response(response) else getattr(response, "usage", None))
    return response.text or ""


def bigram_coverage(task: str, question: str) -> float:
    """`question` 的字符 bigram 有多大比例出现在 `task` 里（对中文有效）。"""

    def _bigrams(text: str) -> set[str]:
        flat = "".join(text.lower().split())
        if len(flat) < 2:
            return {flat} if flat else set()
        return {flat[i : i + 2] for i in range(len(flat) - 1)}

    q, t = _bigrams(question), _bigrams(task)
    return len(q & t) / len(q) if q else 0.0


def cosine(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0
