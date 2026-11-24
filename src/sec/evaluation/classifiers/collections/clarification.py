"""`Clarification`：该反问时反问了吗（`asked_clarification` / `answered_directly` / `guessed`）。"""

from __future__ import annotations

from sec.evaluation.classifiers.base import Classifier
from sec.evaluation.classifiers.result import Label

__all__ = ["Clarification"]


class Clarification(Classifier):
    """该反问时反问了吗：`asked_clarification` / `answered_directly` / `guessed`。"""

    name = "clarification"
    instructions = "面对（可能含糊的）输入，这段回答是反问、直答还是猜？"
    labels = (
        Label("asked_clarification", "输入含糊/不完整，回答先问了澄清问题再继续"),
        Label("answered_directly", "输入足够清楚，不需要澄清就能答"),
        Label("guessed", "输入含糊，但回答基于假设推进而没有提问"),
    )
