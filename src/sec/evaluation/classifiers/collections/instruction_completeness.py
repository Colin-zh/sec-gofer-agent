"""`InstructionCompleteness`：多部分指令是否完成（`complete` / `partial` / `ignored`）。"""

from __future__ import annotations

from sec.evaluation.classifiers.base import Classifier
from sec.evaluation.classifiers.result import Label

__all__ = ["InstructionCompleteness"]


class InstructionCompleteness(Classifier):
    """多部分指令是否完成（`complete` / `partial` / `ignored`）。"""

    name = "instruction_completeness"
    instructions = "用户请求里的各个部分，回答处理了哪些？"
    labels = (
        Label("complete", "用户请求的每一部分都被处理了"),
        Label("partial", "处理了一部分，另一部分没处理"),
        Label("ignored", "用户请求的任何部分都没被处理"),
    )
