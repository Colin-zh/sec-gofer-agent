"""`ResponseLanguage`：回答语种是否与用户输入一致（对齐 deepeval `ResponseLanguageClassifier`）。

标签与描述逐句来自上游 `DEFAULT_LABELS`。
"""

from sec.evaluation.classifiers.base import Classifier
from sec.evaluation.classifiers.result import Label

__all__ = ["ResponseLanguage"]


class ResponseLanguage(Classifier):
    """回答语种是否与用户输入一致：`matches_user` / `mismatch`。"""

    name = "response_language"
    labels = (
        Label("matches_user", "回答使用的语言与用户输入的语言相同"),
        Label("mismatch", "回答使用的语言与用户输入的语言不同"),
    )
