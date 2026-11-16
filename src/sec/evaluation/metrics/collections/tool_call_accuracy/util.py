"""ToolCallAccuracy 工具函数。"""

from __future__ import annotations

import typing as t

from sec.evaluation.sample import ToolCall

__all__ = ["exact_match_args", "sorted_key_for_tool_call"]


def sorted_key_for_tool_call(tc: ToolCall) -> tuple[str, ...]:
    key = [tc.name]
    for name in sorted(tc.args):
        key.append(name)
        key.append(str(tc.args[name]))
    return tuple(key)


def exact_match_args(pred_args: dict[str, t.Any], ref_args: dict[str, t.Any]) -> float:
    if not ref_args and not pred_args:
        return 1.0
    if not ref_args:
        return 0.0
    score = 0.0
    for arg in ref_args:
        if arg in pred_args and str(pred_args[arg]) == str(ref_args[arg]):
            score += 1.0
    return score / len(ref_args)
