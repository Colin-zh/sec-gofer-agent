"""`InstructionCompleteness`：用户请求的各部分是否都被处理（对齐 deepeval 同名分类器）。

标签与描述逐句来自上游 `DEFAULT_LABELS`。
"""

from sec.evaluation.classifiers.base import Classifier
from sec.evaluation.classifiers.result import Label

__all__ = ["InstructionCompleteness"]


class InstructionCompleteness(Classifier):
    """多部分请求是否完成：`complete` / `partial` / `ignored`。"""

    name = "instruction_completeness"
    labels = (
        Label("complete", "回答处理了用户请求的每一个部分"),
        Label("partial", "用户请求的一部分被处理了，另一部分没有"),
        Label("ignored", "用户请求的任何部分都没有被处理"),
    )
