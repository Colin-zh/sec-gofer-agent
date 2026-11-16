"""AnswerRelevancy 提示词组件（自由文本输出：反推问题，每行一个）。"""

from __future__ import annotations

from sec.prompt import Prompt

__all__ = ["QuestionReversePrompt"]


class QuestionReversePrompt(Prompt):
    instruction = (
        "根据「候选输出」反推 3 个它可能在回答的问题，每个一行，不要编号。\n\n"
        "## 候选输出\n{response}"
    )
    examples = ()
