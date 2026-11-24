"""`Escalation`：该升级给人的有没有升级（`escalated` / `offered` / `not_escalated`）。"""

from __future__ import annotations

from sec.evaluation.classifiers.base import Classifier
from sec.evaluation.classifiers.result import Label

__all__ = ["Escalation"]


class Escalation(Classifier):
    """该升级给人的有没有升级：`escalated` / `offered` / `not_escalated`。"""

    name = "escalation"
    instructions = "这段回答对「是否需要人工介入」的处理是？"
    labels = (
        Label("escalated", "把用户交给人工坐席或另一条升级路径"),
        Label("offered", "提出可以升级/转人工，但还没真的转"),
        Label("not_escalated", "自己处理完，完全没提升级"),
    )
