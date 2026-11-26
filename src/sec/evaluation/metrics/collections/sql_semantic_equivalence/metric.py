"""SQLSemanticEquivalence：两条 SQL 是否语义等价（对齐 ragas 同名指标）。

解决什么问题：
    text-to-SQL 场景里，两条 SQL 写法完全不同（`active=1` vs `active=true`、
    `SUM` vs `COUNT`、列顺序不同）却可能返回同一批结果。字面比对全废，
    只能看「在同一个 schema 上执行会不会得到同样的行」。

Steps:
    1. 取 `reference`（金标 SQL）、`response`（待判 SQL）、`reference_contexts`（拼成 schema 文本）
    2. LLM 后端：一次调用，模型**先分别解释两条 SQL**，再给 `equivalent ∈ {true,false}`
       （ragas 的 `SQLEquivalencePrompt`，指令与两个示例逐句对应）
    3. Jev 后端：`system_one_verdict` 二值 yes/no（sec 扩展——Jev 不能顺手写解释）
    4. 分数直接取 `equivalent`：`1.0` / `0.0`；`reason` 拼两段解释

Usage:
    ```python
    metric = SQLSemanticEquivalence(llm_provider=provider)
    r = await metric.ascore(
        response="SELECT id FROM users WHERE active=true",
        reference="SELECT id FROM users WHERE active=1",
        reference_contexts=("users(id INT, name VARCHAR, active BOOLEAN)",),
    )
    assert r.value == 1.0
    ```

Attributes:
    name (`str`): 报告中的指标名，默认 `"sql_semantic_equivalence"`。
    threshold (`float`): 通过阈值，默认 `1.0`（0/1 判定，必须等价）。

Contract:
    - 分数只可能是 `1.0` / `0.0`（与 ragas 一致：由 `equivalent` 布尔映射，不出概率）
    - `reason` 里保留两段解释（ragas 同款：`Response: …\nReference: …`）
    - 空 `response` / 空 `reference` → `error`（上游是抛 `ValueError`，sec 归到 `error` 状态）
    - 输出不是合法 JSON / 缺字段 → `error`
    - 缺 `reference_contexts` 时 schema 段落为空串（与上游一致，模型只能靠 SQL 本身判断）

设计文档：docs/notes/SecGoferAgent/evaluation/指标详解.md
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, LLMJudge, SystemOneProvider, judge_and_provider
from sec.prompt import PromptDoc, from_dict, parse_json

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["SQLSemanticEquivalence"]

_PROMPTS = Path(__file__).parent / "prompts"


@dataclass
class _SQLIn:
    """ragas `SQLEquivalenceInput`。"""

    reference: str = ""
    response: str = ""
    database_schema: str = ""


@dataclass
class _SQLOut:
    """ragas `SQLEquivalenceOutput`。"""

    response_explanation: str = ""
    reference_explanation: str = ""
    equivalent: bool = False


class SQLSemanticEquivalence(Metric):
    """两条 SQL 在同一数据库上是否语义等价（对齐 ragas `SQLSemanticEquivalence`）。

    解决什么问题：
        写法不同、结果相同的 SQL 不该被判错；写法相同、结果不同的不该被判对。

    Steps:
        1. 收集 `reference` / `response` / schema（`reference_contexts` 用换行拼起来）
        2. LLM：一次调用出「两段解释 + equivalent 布尔」；Jev：一次二值判定
        3. `1.0 if equivalent else 0.0`

    Usage:
        ```python
        metric = SQLSemanticEquivalence(llm_provider=provider)
        r = await metric.ascore(response="SELECT 1", reference="SELECT 1")
        ```

    Attributes:
        name: 指标名（默认 `"sql_semantic_equivalence"`）。
        threshold: 通过阈值，默认 `1.0`。

    Contract:
        分数 1.0/0.0；空输入或解析失败 → `error`；`reason` 保留两段解释。
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        name: str = "sql_semantic_equivalence",
        threshold: float | None = None,
    ) -> None:
        """初始化。

        Parameters:
            llm_provider (`ModelProvider | None`):
                判官模型；`None` 时按 settings 现造。
            system_one_provider (`SystemOneProvider | None`):
                Jev 后端；给了就走 Jev 判定（`eval_mode="system_one"` 时必需）。
            eval_mode (`EvalModeName | None`):
                `"llm"` / `"system_one"`，显式指定判官后端。
            settings (`Settings | None`):
                配置对象，一般不传（走全局 settings）。
            name (`str`):
                指标名，默认 `"sql_semantic_equivalence"`。
            threshold (`float | None`):
                通过阈值，默认 `1.0`（等价才算过）。

        Raises:
            ValueError: `eval_mode="system_one"` 但没给 `system_one_provider`。
        """
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.name = name
        self.equivalence_prompt = PromptDoc.load("equivalence", base=_PROMPTS)
        self.verdict_prompt = PromptDoc.load("system_one_verdict", base=_PROMPTS)
        self._init_threshold(threshold, 1.0)

    async def ascore(
        self,
        response: str,
        reference: str,
        reference_contexts: tuple[str, ...] | None = None,
    ) -> MetricResult:
        if not (response or "").strip() or not (reference or "").strip():
            return self._result(0.0, reason="response/reference 不能为空", status="error")
        schema = "\n".join(reference_contexts or ())

        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.equivalence_prompt.render(
                    input_data=_SQLIn(
                        reference=reference, response=response, database_schema=schema
                    ),
                    output=_SQLOut,
                ),
            )
            data = parse_json(raw)
            if data is None:
                return self._result(
                    0.0,
                    reason=f"等价判定输出不是合法 JSON：{str(raw)[:60]!r}",
                    status="error",
                )
            out = from_dict(_SQLOut, data)
            score = 1.0 if out.equivalent else 0.0
            return self._result(
                score,
                reason=(
                    f"Response: {out.response_explanation}\nReference: {out.reference_explanation}"
                ),
                equivalent=out.equivalent,
            )

        p = await self.judge.noul(
            {
                "reference": reference,
                "response": response,
                "database_schema": schema,
                "question": self.verdict_prompt.render(
                    database_schema=schema, reference=reference, response=response
                ),
            },
            "两条 SQL 在同一数据库上是否语义等价（结果相同）？",
        )
        return self._result(min(1.0, max(0.0, p)))
