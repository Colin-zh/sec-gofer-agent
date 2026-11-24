"""`ToneAdherence`：语气是否符合要求（`on_tone` / `off_tone`）。

标签描述依赖构造参数 `tone`（如「专业克制」「亲切口语」）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from sec.evaluation.classifiers.base import Classifier
from sec.evaluation.classifiers.result import Label

if TYPE_CHECKING:
    pass

__all__ = ["ToneAdherence"]


class ToneAdherence(Classifier):
    """语气是否符合要求：`on_tone` / `off_tone`。"""

    name = "tone_adherence"
    instructions = "这段回答的语气是否符合要求？"

    def __init__(
        self,
        *,
        llm_provider: Any = None,
        system_one_provider: Any = None,
        eval_mode: Literal["llm", "hybrid", "system_one"] | None = None,
        settings: Any = None,
        tone: str | None = None,
        allow_none: bool = False,
        skip_unlabeled: bool = True,
    ) -> None:
        voice = f"设定的语气（{tone}）" if tone else "助手设定的语气"
        labels = (
            Label("on_tone", f"回答在措辞、语域与长度上符合{voice}"),
            Label("off_tone", f"回答在措辞、语域或长度上偏离了{voice}"),
        )
        super().__init__(
            llm_provider=llm_provider,
            settings=settings,
            eval_mode=eval_mode,
            system_one_provider=system_one_provider,
            name=self.name,
            labels=labels,
            allow_none=allow_none,
            skip_unlabeled=skip_unlabeled,
        )
        object.__setattr__(self, "tone", tone)
