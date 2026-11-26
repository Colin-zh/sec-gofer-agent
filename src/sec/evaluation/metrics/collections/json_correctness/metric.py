"""JsonCorrectness：输出是不是合法 JSON 且符合给定 schema（对齐 deepeval `JsonCorrectnessMetric`）。

解决什么问题：
    「结构化输出」硬约束的**零模型**校验——下游要 `json.loads` 一把过、字段一个不少、类型都对。
    用 LLM 判「JSON 对不对」既贵又会判错，用 schema 校验是确定的。

Steps:
    1. 取 `response`（要求是 JSON 文本）
    2. `expected_schema.model_validate_json(response)` 校验（pydantic）
    3. 通过 → 1.0；失败 → 0.0 + `format_mismatch` 诊断，并把 pydantic 的报错原文放进 `reason`

Usage:
    ```python
    from pydantic import BaseModel
    from sec.evaluation.metrics.collections import JsonCorrectness

    class Order(BaseModel):
        order_id: str
        amount: float

    metric = JsonCorrectness(expected_schema=Order)
    await metric.ascore(response='{"order_id": "A1", "amount": 9.9}')   # 1.0
    await metric.ascore(response='{"order_id": 1}')                     # 0.0（类型错 + 缺字段）
    ```

Attributes:
    expected_schema (`type[BaseModel]`): 期望的 pydantic 模型类。
    name (`str`): 报告中的指标名，默认 `"json_correctness"`。
    strict_mode (`bool`): 是否采用「全对才过」口径（上游默认 `True`，阈值被强制为 1.0）。

Contract:
    - 判据是 **pydantic 校验**（`model_validate_json`），不调 LLM
    - 通过 → 1.0，失败 → 0.0，无中间分
    - 与上游的差异：deepeval 用 LLM 生成一句 `reason`，sec 直接复用 pydantic 报错文本
      （更准、零成本）；`strict_mode=True` 时阈值固定 1.0，与上游一致
    - 缺 `response` / 空串 → 0.0（空输出确实不满足结构要求，不属「无法判定」）
"""

from __future__ import annotations

from typing import Any

from sec.evaluation.metrics._llm import clip
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import Diagnosis, MetricResult

__all__ = ["JsonCorrectness"]


class JsonCorrectness(Metric):
    """输出是合法 JSON 且符合 schema（pydantic 校验，对齐 deepeval `JsonCorrectnessMetric`）。

    解决什么问题：
        下游要解析的结构化输出，必须有确定的通过/不通过判定。

    Steps:
        1. `expected_schema.model_validate_json(response)`
        2. 通过 1.0 / 失败 0.0（`format_mismatch` + pydantic 报错原文）

    Usage:
        ```python
        metric = JsonCorrectness(expected_schema=Order)
        assert (await metric.ascore(response='{"order_id":"A1","amount":9.9}')).value == 1.0
        ```

    Attributes:
        expected_schema: 期望的 pydantic 模型类。
        name: 指标名（默认 `"json_correctness"`）。
        strict_mode: 是否「全对才过」（默认 `True`）。

    Contract:
        pydantic 校验；1.0/0.0 二值；不调 LLM。
    """

    def __init__(
        self,
        expected_schema: type[Any],
        name: str = "json_correctness",
        strict_mode: bool = True,
        threshold: float | None = None,
    ) -> None:
        """初始化。

        Parameters:
            expected_schema (`type[pydantic.BaseModel]`):
                期望的 pydantic 模型类，内部用 `model_validate_json` 校验。
            name (`str`):
                指标名，默认 `"json_correctness"`。
            strict_mode (`bool`):
                `True`（默认）时阈值固定为 `1.0`，与上游一致；`False` 时用传入的 `threshold`。
            threshold (`float | None`):
                通过阈值；`strict_mode=True` 时会被忽略。

        Raises:
            ValueError: `expected_schema` 没有 `model_validate_json`（不是 pydantic 模型类）。
        """
        if not hasattr(expected_schema, "model_validate_json"):
            raise ValueError("expected_schema 必须是 pydantic 模型类（需有 model_validate_json）")
        self.expected_schema = expected_schema
        self.name = name
        self.strict_mode = strict_mode
        self._init_threshold(1.0 if strict_mode else threshold, 1.0)

    async def ascore(self, response: str) -> MetricResult:
        if not (response or "").strip():
            return self._result(
                0.0,
                reason="输出为空，不是合法 JSON",
                diagnosis=Diagnosis(category="format_mismatch", evidence=("",)),
            )
        try:
            self.expected_schema.model_validate_json(response)
        except Exception as exc:  # pydantic.ValidationError / json 解析错误
            detail = str(exc).replace("\n", " ")
            return self._result(
                0.0,
                reason=f"schema 校验失败：{clip(detail, 300)}",
                diagnosis=Diagnosis(category="format_mismatch", evidence=(clip(response, 200),)),
            )
        return self._result(1.0)
