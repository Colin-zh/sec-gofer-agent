"""`ToneAdherence`：语气是否符合要求（对齐 deepeval `ToneAdherenceClassifier`）。

标签描述依赖构造参数 `tone`；描述逐句来自上游 `_default_labels`。
"""

from __future__ import annotations

from typing import Any

from sec.evaluation.classifiers.base import Classifier
from sec.evaluation.classifiers.result import Label

__all__ = ["ToneAdherence"]


class ToneAdherence(Classifier):
    """语气是否符合要求：`on_tone` / `off_tone`。"""

    name = "tone_adherence"

    def __init__(
        self,
        *,
        llm_provider: Any = None,
        tone: str | None = None,
        allow_none: bool = False,
        **kwargs: Any,
    ) -> None:
        """初始化。

        Parameters:
            llm_provider (`ModelProvider | None`): 判官模型。
            tone (`str | None`): 设定的语气（如「专业克制」）；`None` 表示「助手设定的语气」。
            allow_none (`bool`): 是否允许 `NONE`。
            **kwargs (`Any`): 透传给 `Classifier`。
        """
        voice = f"设定的语气（{tone}）" if tone else "助手设定的语气"
        labels = [
            Label("on_tone", f"回答在措辞、语域与长度上都符合{voice}"),
            Label("off_tone", f"回答在措辞、语域或长度上偏离了{voice}"),
        ]
        super().__init__(
            llm_provider=llm_provider,
            name="tone_adherence",
            labels=labels,
            allow_none=allow_none,
            **kwargs,
        )
        object.__setattr__(self, "tone", tone)
