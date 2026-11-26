"""Metric 基类：对齐 ragas `BaseMetric`（`ascore(**columns) -> MetricResult`）。

关键约定（见 docs/notes/SecGoferAgent/evaluation/指标清单.md）：
- **签名即契约**：子类用显式命名参数声明所需列（ragas 新版风格），
  `required_columns()` 内省 `ascore` 的参数名，无显式 `_required_columns`。
- `_result()` 助手统一构造 `MetricResult`（`name` / `threshold` 自动填入）。
"""

from __future__ import annotations

import asyncio
import inspect
import types
import typing as t
from typing import Literal

from sec.evaluation.metrics.result import (
    DEFAULT_THRESHOLD,
    Diagnosis,
    MetricResult,
    Status,
)

if t.TYPE_CHECKING:
    from collections.abc import Mapping

    from sec.prompt import Prompt, SchemaPrompt

__all__ = ["Metric"]


class Metric:
    """指标基类。子类定义 `ascore(**columns)`，列名即 ragas 列名。

    - **签名即契约**：`required_columns()` 内省 `ascore` 的参数名，无显式声明。
    - `_result()` 助手统一构造 `MetricResult`（`name` / `threshold` 自动填入）。
    """

    name: str
    threshold: float = DEFAULT_THRESHOLD
    lower_is_better: bool = False
    threshold_explicit: bool = False
    """阈值是不是**人配的**（`TopicAdherence(threshold=0.5)` 也算配了）。

    不能用「值 != 默认值」判断：显式传 `0.5` 和没传，值完全相同。
    所以构造器统一用 `None` 作哨兵：`threshold: float | None = None`，
    传了才把 `threshold_explicit` 置 True。
    """
    strict_mode: bool = False
    """**部分正确不算通过**：`value` 二值化（`>= threshold` → 1.0，否则 0.0）。

    安全场景里 0.8 分的「部分泄露」和 0.0 一样不可接受——这条让阈值变成硬开关。
    """
    requires_trace: bool = False
    """需要 `LLMTestCase.trace`（轨迹指标）。

    `validation.validate_metrics` 用它做**入口报错**：配了轨迹指标但样本没 trace，
    直接抛 `ValueError`，而不是等指标内部拿到 `None` 再 `skipped`。
    """
    requires_reference: bool = False
    """True 时样本**必须**有 `reference`；空 reference → `status="skipped"`。

    为什么不是 0 分：没有金标时「达成度」无从判断，给 0 分等于把「没数据」
    说成「做得很差」（见 metric.md 的契约）。
    """
    sample_type: Literal["single", "multi"] | None = None
    """样本类型约束（`None` = 不限）。

    多轮指标（工具轨迹 / 话题 / 目标达成）必须显式声明，否则
    `validation.validate_metrics` 无法判断「单轮样本配了多轮指标」这种错配——
    而错配的后果是指标拿到 `str` 当 `tuple` 用，崩在指标内部。
    """
    allowed_values: t.Any = (0.0, 1.0)
    ascore: t.Callable[..., t.Coroutine[t.Any, t.Any, MetricResult]]

    def score(self, **columns: t.Any) -> MetricResult:
        """同步包装（ragas 同款）；async 上下文里请用 `ascore`。"""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            from sec.utils.aio import run_sync

            return run_sync(self.ascore(**columns))
        raise RuntimeError("不能在 async 上下文里调用 score()，请用 ascore()")

    @staticmethod
    def _texts(
        contexts: t.Any,  # noqa: ANN401 — 接受 `tuple[str | RetrievedContext, ...]` 或 None
    ) -> tuple[str, ...]:
        """把上下文列摊平成纯文本（**直接调用 `ascore` 时也安全**）。

        runner 已经按 `accepts_sources` 摊平过一次；这里是为「用户按文档示例直接
        `metric.ascore(case.response, case.retrieved_contexts)`」兜底——否则
        `RetrievedContext` 会漏进 `" ".join(...)` / 字符串比较里炸掉。
        """
        from sec.evaluation.sample import flatten_texts

        return flatten_texts(contexts) or ()

    def required_columns(self) -> tuple[str, ...]:
        """内省 `ascore` 签名（ragas 风格：签名即契约）。"""
        params = inspect.signature(self.ascore).parameters
        return tuple(
            name
            for name, p in params.items()
            if name != "self"
            and p.kind not in (inspect.Parameter.VAR_KEYWORD, inspect.Parameter.VAR_POSITIONAL)
        )

    # ── prompt 访问器（ragas `get_prompts()` / `set_prompts()` 的等价物）──

    def prompts(self) -> dict[str, Prompt | SchemaPrompt[t.Any, t.Any]]:
        """本指标挂着的 prompt 对象（属性名 → prompt）。

        靠内省 `vars(self)`，所以**派生类不用改一行**就能被 `GeneticOptimizer`
        和 `calibration.align()` 找到可改的 instruction：

        ```python
        Faithfulness().prompts()      # 4 个 PromptDoc：断言 / 事实清单 / 两种判定
        SummaryScore().prompts()      # 3 个
        GEval().prompts()             # {}（直接拼字符串调 ask，没有 prompt 对象）
        ```
        """
        from sec.prompt import Prompt, SchemaPrompt

        return {
            name: value
            for name, value in vars(self).items()
            if isinstance(value, (Prompt, SchemaPrompt))
        }

    def prompt_instructions(self) -> dict[str, str]:
        """当前每个 prompt 的 instruction 文本（作优化器的种子）。"""
        return {name: item.instruction for name, item in self.prompts().items()}

    def set_instructions(self, mapping: Mapping[str, str]) -> None:
        """批量改写 instruction（**只改实例，不动类属性**）。

        Args:
            mapping: `{prompt 属性名: 新 instruction}`。

        Raises:
            KeyError: 出现了本指标没有的 prompt 名（拼错就快爆，不要静默忽略）。
        """
        prompts = self.prompts()
        unknown = sorted(set(mapping) - set(prompts))
        if unknown:
            raise KeyError(
                f"{getattr(self, 'name', type(self).__name__)} 没有这些 prompt: {unknown}"
                f"（已有 {sorted(prompts)}）"
            )
        for name, text in mapping.items():
            prompts[name].instruction = text

    def turn_columns(self) -> tuple[str, ...]:
        """多轮指标需要的 `Turn` 字段（如 `("content", "retrieval_context")`）。

        单轮指标返回 `()`。`validation` 用它检查「样本的 turns 里到底有没有这些字段」——
        比只检查最外层 `turns` 列更早发现问题（如「这批会话没有检索线索，
        `TurnFaithfulness` 跑不了」）。
        """
        return ()

    def optional_columns(self) -> tuple[str, ...]:
        """`ascore` 里声明为 `X | None` 的列——缺列时指标**自己会跳过**。

        `ExactMatch.ascore(reference: str | None, response: str)` 就是这类：
        没有 `reference` 它返回 `status="skipped"`，所以跑前校验不该把
        「数据集漏了 reference」一律当错误。
        """
        try:
            hints = t.get_type_hints(self.ascore)
        except Exception:  # noqa: BLE001 — 前向引用解析失败就当作「全部必填」
            return ()
        out: list[str] = []
        for name in self.required_columns():
            annotation = hints.get(name)
            if annotation is None:
                continue
            if t.get_origin(annotation) in (t.Union, types.UnionType) and type(None) in t.get_args(
                annotation
            ):
                out.append(name)
        return tuple(out)

    def _init_threshold(self, threshold: float | None, default: float) -> None:
        """阈值统一入口（**唯一**实现，别再在各构造器里抄两行）。

        - `threshold is None` → 用指标自己的默认值（`0.8` / `1.0` / `3.0` …）
        - 「是否人配」：显式传了算配；指标自带默认值不是通用 `0.5` 也算作者刻意的配

        ```python
        self._init_threshold(threshold, 0.8)      # 而不是 self.threshold = ...
        ```
        """
        self.threshold = default if threshold is None else threshold
        self.threshold_explicit = threshold is not None or default != DEFAULT_THRESHOLD

    def __init_subclass__(cls, **kwargs: t.Any) -> None:
        """作者在**类体里**写了 `threshold`（哪怕是 0.5）→ 这就是刻意的配置。

        内联指标通常这么写：

        ```python
        class ToolCoverage(Metric):
            threshold = 0.5          # ← 这里写了，就该算「人配阈值」
        ```

        没有这层，`threshold_explicit` 会沿用基类的 `False`，
        报告把这种内联指标一律列进「未判指标」。子类不写 `threshold` 时
        继承父类的结论（如 `RubricsScoreWithReference` 继承 3.0 / True）。
        """
        super().__init_subclass__(**kwargs)
        if "threshold" in cls.__dict__:
            cls.threshold_explicit = True

    def _skip_without_reference(self, reference: str | None) -> MetricResult | None:
        """`requires_reference=True` 且 reference 为空时，返回一条 skipped 结果。"""
        if self.requires_reference and not (reference or "").strip():
            return self._result(
                0.0, reason="样本没有 reference，无法判断是否达成", status="skipped"
            )
        return None

    def passed(self, value: float) -> bool:
        """这个值算不算过（`lower_is_better` 时反向比较）。"""
        if self.lower_is_better:
            return value <= self.threshold
        return value >= self.threshold

    def _result(
        self,
        value: float,
        *,
        reason: str = "",
        status: Status = "scored",
        diagnosis: Diagnosis | None = None,
        **traces: t.Any,
    ) -> MetricResult:
        """构造 `MetricResult`，`metric` / `threshold` 自动取自本指标。

        `reason` 留空时**自动补一句**（值 + 阈值 + 通过与否）：
        通过的结果也必须有话说——报告里一行 `1.00` 加一句空 reason，
        读的人没法判断「是没判」还是「判了且全过」。
        """
        if self.strict_mode:
            passed = value <= self.threshold if self.lower_is_better else value >= self.threshold
            value = 1.0 if passed else 0.0
        judge = getattr(self, "judge", None)
        if judge is not None:
            # 报告要能自证「这次到底走的 LLM 还是 Jev」（同一个指标可换后端）
            traces.setdefault("backend", type(judge).__name__)
        if not reason and status == "scored":
            score_line = (
                f"value={value:.2f} ≤ {self.threshold:.2f}（越低越好）"
                if self.lower_is_better
                else f"value={value:.2f}（阈值 {self.threshold:.2f}）"
            )
            reason = f"{score_line}，通过" if self.passed(value) else f"{score_line}，未通过"
        return MetricResult(
            metric=self.name,
            value=value,
            reason=reason,
            status=status,
            diagnosis=diagnosis,
            threshold=self.threshold,
            lower_is_better=self.lower_is_better,
            # 阈值是人配的还是默认 0.5？报告靠它区分「判过」与「未判」。
            threshold_explicit=self.threshold_explicit,
            traces=traces,
        )
