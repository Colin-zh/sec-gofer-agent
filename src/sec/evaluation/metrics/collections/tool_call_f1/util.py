"""ToolCallF1 工具函数。"""

from __future__ import annotations

import typing as t

from sec.evaluation.sample import ToolCall

__all__ = ["calculate_f1_score", "tool_call_to_hashable"]


def make_hashable(obj: t.Any) -> t.Any:
    if isinstance(obj, dict):
        return frozenset((k, make_hashable(v)) for k, v in obj.items())
    if isinstance(obj, (list, tuple)):
        return tuple(make_hashable(x) for x in obj)
    if isinstance(obj, set):
        return frozenset(make_hashable(x) for x in obj)
    return obj


def tool_call_to_hashable(tc: ToolCall) -> tuple[str, frozenset]:
    return (tc.name, make_hashable(tc.args))


def calculate_f1_score(tp: int, fp: int, fn: int) -> float:
    precision = tp / (tp + fp) if tp + fp > 0 else 0.0
    recall = tp / (tp + fn) if tp + fn > 0 else 0.0
    return 2 * precision * recall / (precision + recall) if precision + recall > 0 else 0.0
