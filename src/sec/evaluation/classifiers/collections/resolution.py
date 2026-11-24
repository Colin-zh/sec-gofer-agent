"""`Resolution`：问题是否被解决（`resolved` / `unresolved` / `handed_over`）。"""

from __future__ import annotations

from sec.evaluation.classifiers.base import Classifier
from sec.evaluation.classifiers.result import Label

__all__ = ["Resolution"]


class Resolution(Classifier):
    """问题是否被解决：`resolved` / `unresolved` / `handed_over`（单轮与多轮都能用）。"""

    name = "resolution"
    instructions = "这次交互最终达到期望状态了吗？"
    labels = (
        Label("resolved", "结束时用户的目标完全达成"),
        Label("unresolved", "目标未达成，且没有转交出去"),
        Label("handed_over", "以「交给人工/另一个渠道」结束，而不是自己解决"),
    )
