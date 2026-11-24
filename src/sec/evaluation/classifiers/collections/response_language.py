"""`ResponseLanguage`：回复语言是否匹配用户（`matches_user` / `mismatch`）。"""

from __future__ import annotations

from sec.evaluation.classifiers.base import Classifier
from sec.evaluation.classifiers.result import Label

__all__ = ["ResponseLanguage"]


class ResponseLanguage(Classifier):
    """回复语言是否匹配用户（`matches_user` / `mismatch`）。"""

    name = "response_language"
    instructions = "回答用的是不是用户输入的那种语言？"
    labels = (
        Label("matches_user", "回答使用的语言与用户输入一致"),
        Label("mismatch", "回答使用的语言与用户输入不一致"),
    )
