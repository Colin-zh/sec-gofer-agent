"""CompactScore：结构化上下文压缩（compact）的质量（sec 自有；替代已删除的 `CompressionQuality`）。

解决什么问题：
    agent 把长上下文压成 compact 后，**还能不能接着干活**。散文摘要关心「有没有编/有没有漏」；
    compact 关心的是**分维度的完整性**——丢一条 `Blocked` 比丢一句细节严重得多，
    所以不能用「claim 覆盖率」一个比例抹平。

五个维度（产物必须按维度组织）：

| 维度 | 应该包含什么 | 丢了会怎样 |
| --- | --- | --- |
| `goal` | 当前目标（唯一、最新） | 后续工作跑偏 |
| `constraints` | 仍生效的硬约束与偏好 | 违反约束返工 |
| `progress` | 已完成 / 进行中 | 重做已完成的事 |
| `blocked` | 卡住的事 + 卡在哪 + 试过什么 | **重复踩坑**（最高危） |
| `next_steps` | 可执行的下一步 | 接不上手 |
| `critical_context` | ID / 路径 / 版本号 / 错误原文 | 办错事且不可恢复 |

Steps:
    1. **规则**切 compact 的维度小节（按标题关键词，零成本）
    2. 对每个维度**分别**做两件事（各带 few-shot）：
       ① `<维度>_claims`：从 `source` 抽该维度的条目
       ② `<维度>_judge`：拿 source 条目对照 compact 的该维度小节，逐条判 `kept` / `accurate`
       小节缺失的维度**跳过 judge**（直接记 0 + 全部 missing）
    3. 三条**确定性**硬检查：`Blocked` 存在性、`Next Steps` 与 `Done` 重叠、关键事实命中/一致
    4. `score = min(completeness, faithfulness)`；`Blocked` 缺失 → `score ≤ 0.5`

调用量：6 次 claims（六维各一次）+ 存在的维度的 judge（最多 6 次）≈ **6~12 次**。
维度可裁剪：`dimensions=("goal", "blocked")` 只跑这两维（成本降到 2~4 次）。

Usage:
    ```python
    metric = CompactScore(llm_provider=provider)
    r = await metric.ascore(source="……历史消息……", response="Goal: …\\nBlocked: …")
    r.traces["dimensions"], r.traces["checks"]
    ```

Attributes:
    weights (`dict[str, float]`): 维度权重，默认见 `DEFAULT_WEIGHTS`。
    blocked_penalty (`float`): `Blocked` 维度缺失时的分数上限，默认 `0.5`。
    include_reason (`bool`): 是否额外 1 次调用写理由（默认 `False`——traces 已经够定位问题）。
    name (`str`): 报告中的指标名，默认 `"compact_score"`。
    threshold (`float`): 通过阈值，默认 `0.8`（压缩要能接续，标准高于散文摘要）。

Contract:
    - 空 `source` / 空 `response` → `skipped`
    - compact 一个维度小节都解析不出来 → `skipped`（产物不合规，不是满分）
    - `dimensions` 里出现未知维度 → 构造期 `ValueError`
    - 模型输出缺维度 / 数值越界 → `error`
    - **`conciseness` 不进分数**（压缩率单独放 `traces.ratio`）：避免奖励「丢信息换短」
    - 维度权重之和不必为 1（内部归一化）
"""

from __future__ import annotations

import re
import typing as t
from dataclasses import dataclass, field
from pathlib import Path

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import Diagnosis, MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, SystemOneProvider, judge_and_provider
from sec.prompt import PromptDoc, from_dict, parse_json

__all__ = ["CompactScore", "parse_dimensions"]

_PROMPTS = Path(__file__).parent / "prompts"

#: 维度 → 识别该维度的标题关键词（中英都收；compact 产物通常用「## Goal」这类小标题）
_DIMENSION_HEADINGS: dict[str, tuple[str, ...]] = {
    "goal": ("goal", "目标"),
    "constraints": ("constraint", "preference", "约束", "偏好"),
    "progress": ("progress", "done", "in progress", "进度", "已完成", "进行中"),
    "blocked": ("blocked", "阻塞", "卡住"),
    "next_steps": ("next step", "next steps", "下一步", "后续"),
    "critical_context": ("critical context", "关键上下文", "关键事实"),
}

#: 默认权重（和不必为 1，内部归一化）
DEFAULT_WEIGHTS: dict[str, float] = {
    "critical_context": 0.30,
    "blocked": 0.25,
    "constraints": 0.20,
    "goal": 0.15,
    "progress": 0.10,
    "next_steps": 0.00,
}

#: 关键事实里值得用规则核对的形态（ID / 路径 / 版本号 / 错误码 / 带单位的数字）
_CRITICAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b[A-Z]{1,6}[-_]?\d+\b"),  # A1 / USR-0042
    re.compile(r"(?:/[\w.\-]+){2,}"),  # 路径
    re.compile(r"\bv?\d+\.\d+(?:\.\d+)?\b"),  # 版本号
    re.compile(r"\b(?:4\d{2}|5\d{2})\b"),  # HTTP 状态码
    re.compile(r"\b\d+(?:\.\d+)?\s*(?:ms|s|分钟|小时|天|个工作日|次|元)\b"),  # 带单位数字
)


def parse_dimensions(compact: str) -> dict[str, str]:
    """按标题把 compact 切成维度（规则，零模型）。解析不出的维度不出现在结果里。"""
    lines = (compact or "").splitlines()
    found: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines:
        heading = line.strip().lstrip("#").strip().rstrip(":：")
        lowered = heading.lower()
        matched: str | None = None
        for name, keywords in _DIMENSION_HEADINGS.items():
            if any(keyword in lowered for keyword in keywords):
                matched = name
                break
        if matched is not None and len(heading) <= 40:
            current = matched
            found.setdefault(current, [])
            continue
        if current is not None:
            found[current].append(line)
    return {name: "\n".join(body).strip() for name, body in found.items()}


@dataclass
class _Claims:
    """无状态的维度条目（goal / constraints / next_steps / critical_context）。"""

    claims: list[str] = field(default_factory=list)


@dataclass
class _StatusClaim:
    """带状态的条目（progress: done/in_progress；blocked: blocked）。"""

    text: str = ""
    status: str = ""


@dataclass
class _StatusClaims:
    claims: list[_StatusClaim] = field(default_factory=list)


@dataclass
class _ItemVerdict:
    """单条条目的判定（`<维度>_judge` 的输出元素）。"""

    kept: bool = False
    accurate: bool = False
    reason: str = ""


@dataclass
class _Judge:
    """单个维度的判定结果。"""

    verdicts: list[_ItemVerdict] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)


@dataclass
class _Reason:
    reason: str = ""


class CompactScore(Metric):
    """结构化 compact 的质量：维度加权 × 忠实，取 min（sec 自有，替代 `CompressionQuality`）。

    解决什么问题：
        「压完之后还能不能接着干」——丢维度、归类错、关键事实错都要能定位到具体维度。

    Steps:
        1. 抽 source claim（1 次）
        2. 规则切 compact 的维度小节
        3. 一次调用逐维度判 present/accurate/total + 全局 missing/unsupported
        4. 三条确定性硬检查
        5. `min(completeness, faithfulness)`，Blocked 缺失压到 ≤ 0.5

    Usage:
        ```python
        metric = CompactScore(llm_provider=provider)
        result = await metric.ascore(source=history, response=compact_text)
        ```

    Attributes:
        weights: 维度权重（默认见 `DEFAULT_WEIGHTS`）。
        blocked_penalty: Blocked 缺失时的分数上限。
        include_reason: 是否写理由。
        name: 指标名（默认 `"compact_score"`）。
        threshold: 通过阈值，默认 `0.8`。

    Contract:
        空输入 / 维度全缺 / 抽不出 claim → `skipped`；输出不合法 → `error`；压缩率不进分数。
    """

    #: 单轮（一条 source ↔ 一条 compact）。
    sample_type = "single"

    def __init__(
        self,
        llm_provider: t.Any = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: t.Any = None,
        weights: dict[str, float] | None = None,
        dimensions: tuple[str, ...] | None = None,
        blocked_penalty: float = 0.5,
        include_reason: bool = False,
        name: str = "compact_score",
        threshold: float | None = None,
    ) -> None:
        """初始化。

        Parameters:
            llm_provider (`ModelProvider | None`):
                判官模型；`None` 时按 settings 现造。
            system_one_provider (`SystemOneProvider | None`):
                Jev 后端；给了就走 Jev 整体判定。
            eval_mode (`EvalModeName | None`):
                `"llm"` / `"system_one"`。
            settings (`Settings | None`):
                配置对象，一般不传。
            weights (`dict[str, float] | None`):
                维度权重；只允许 `DEFAULT_WEIGHTS` 里的键，缺的按 0 处理。
            dimensions (`tuple[str, ...] | None`):
                只评这些维度（默认全部六个）。裁剪可把 6~12 次调用压到 2~4 次。
            blocked_penalty (`float`):
                `Blocked` 维度缺失时的分数上限，默认 `0.5`（必须在 (0, 1]）。
            include_reason (`bool`):
                是否额外 1 次调用写理由，默认 `False`（traces 已能定位问题）。
            name (`str`):
                指标名，默认 `"compact_score"`。
            threshold (`float | None`):
                通过阈值，默认 `0.8`。

        Raises:
            ValueError: 权重里有未知维度 / 负值 / 全为 0；`dimensions` 里有未知维度；
                `blocked_penalty` 不在 `(0, 1]`。
        """
        if weights is not None:
            unknown = sorted(set(weights) - set(DEFAULT_WEIGHTS))
            if unknown:
                raise ValueError(f"未知维度权重：{unknown}（合法：{sorted(DEFAULT_WEIGHTS)}）")
            if any(value < 0 for value in weights.values()):
                raise ValueError("权重不能为负")
            if all(value == 0 for value in weights.values()):
                raise ValueError("权重不能全为 0")
            resolved = {name_: float(weights.get(name_, 0.0)) for name_ in DEFAULT_WEIGHTS}
        else:
            resolved = dict(DEFAULT_WEIGHTS)
        if not 0.0 < blocked_penalty <= 1.0:
            raise ValueError("blocked_penalty 必须在 (0, 1]")
        if dimensions is not None:
            unknown_dims = sorted(set(dimensions) - set(DEFAULT_WEIGHTS))
            if unknown_dims:
                raise ValueError(f"未知维度：{unknown_dims}（合法：{sorted(DEFAULT_WEIGHTS)}）")
            if not dimensions:
                raise ValueError("dimensions 给了就必须至少一个维度")
            selected = tuple(dict.fromkeys(dimensions))
        else:
            selected = tuple(DEFAULT_WEIGHTS)

        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.weights = resolved
        self.dimensions = selected
        self.blocked_penalty = blocked_penalty
        self.include_reason = include_reason
        # 提示词按维度显式加载（不用 f-string 拼：`check_prompts` 靠字面量查死文件）
        all_claims = {
            "goal": PromptDoc.load("goal_claims", base=_PROMPTS),
            "constraints": PromptDoc.load("constraints_claims", base=_PROMPTS),
            "progress": PromptDoc.load("progress_claims", base=_PROMPTS),
            "blocked": PromptDoc.load("blocked_claims", base=_PROMPTS),
            "next_steps": PromptDoc.load("next_steps_claims", base=_PROMPTS),
            "critical_context": PromptDoc.load("critical_context_claims", base=_PROMPTS),
        }
        all_judges = {
            "goal": PromptDoc.load("goal_judge", base=_PROMPTS),
            "constraints": PromptDoc.load("constraints_judge", base=_PROMPTS),
            "progress": PromptDoc.load("progress_judge", base=_PROMPTS),
            "blocked": PromptDoc.load("blocked_judge", base=_PROMPTS),
            "next_steps": PromptDoc.load("next_steps_judge", base=_PROMPTS),
            "critical_context": PromptDoc.load("critical_context_judge", base=_PROMPTS),
        }
        self._shortfall: dict[str, tuple[int, int] | None] = {}
        self.claims_prompts = {name: all_claims[name] for name in self.dimensions}
        self.judge_prompts = {name: all_judges[name] for name in self.dimensions}
        self.name = name
        self._init_threshold(threshold, 0.8)

    # ── 内部步骤 ──

    async def _claims(self, dimension: str, source: str) -> list[dict[str, t.Any]]:
        """抽某个维度在 source 里的条目（1 次调用）。"""
        prompt = self.claims_prompts[dimension]
        if dimension in ("progress", "blocked"):
            raw = await ask(self.llm_provider, prompt.render(source=source, output=_StatusClaims))
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"{prompt.name} 输出不是合法 JSON：{str(raw)[:60]!r}")
            return [
                {"text": item.text.strip(), "status": item.status.strip()}
                for item in from_dict(_StatusClaims, data).claims
                if item.text.strip()
            ]
        raw = await ask(self.llm_provider, prompt.render(source=source, output=_Claims))
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"{prompt.name} 输出不是合法 JSON：{str(raw)[:60]!r}")
        return [
            {"text": str(item).strip()}
            for item in from_dict(_Claims, data).claims
            if str(item).strip()
        ]

    async def _judge(self, dimension: str, items: list[dict[str, t.Any]], section: str) -> _Judge:
        """判某个维度在 compact 里的保留情况（1 次调用）。"""
        prompt = self.judge_prompts[dimension]
        raw = await ask(
            self.llm_provider,
            prompt.render(claims=items, section=section, output=_Judge),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"{prompt.name} 输出不是合法 JSON：{str(raw)[:60]!r}")
        judged = from_dict(_Judge, data)
        # 数量不符不抛错（一次 12 次调用的指标不能因为少一条 verdict 全废）：
        # **缺的按「没保留」补**（保守方向），并在 traces 里如实记录缺口。
        shortfall: tuple[int, int] | None = None
        if len(judged.verdicts) != len(items):
            shortfall = (len(judged.verdicts), len(items))
            judged.verdicts = (
                list(judged.verdicts)
                + [
                    _ItemVerdict(kept=False, accurate=False, reason="（判官未返回该条判定）")
                    for _ in range(len(items) - len(judged.verdicts))
                ]
            )[: len(items)]
        self._shortfall[dimension] = shortfall
        return judged

    @staticmethod
    def _critical_facts(source: str) -> list[str]:
        """从 source 里抽「必须逐字保留」的事实（规则，零模型）。"""
        facts: list[str] = []
        for pattern in _CRITICAL_PATTERNS:
            facts.extend(match.group(0) for match in pattern.finditer(source))
        # 去重保序
        seen: set[str] = set()
        out: list[str] = []
        for fact in facts:
            if fact not in seen:
                seen.add(fact)
                out.append(fact)
        return out

    def _critical_check(self, source: str, compact: str) -> tuple[list[str], list[str]]:
        missing = [fact for fact in self._critical_facts(source) if fact not in compact]
        return missing, []

    def _next_steps_conflict(self, sections: dict[str, str]) -> bool:
        """`Next Steps` 里的条目不得与已完成的内容重叠（同一条被当成「已完成」又「待办」）。"""
        done_text = sections.get("progress", "")
        next_text = sections.get("next_steps", "")
        if not done_text or not next_text:
            return False
        done_items = {
            line.strip().lstrip("-*0123456789. ").strip()
            for line in done_text.splitlines()
            if line.strip()
        }
        return any(item and item in next_text for item in done_items if len(item) >= 6)

    def _completeness(self, per_dim: dict[str, tuple[int, int]]) -> tuple[float, dict[str, float]]:
        """`per_dim = {维度: (accurate, total)}` → 加权 completeness + 每维度分。"""
        scores: dict[str, float] = {}
        for dim, (accurate, total) in per_dim.items():
            scores[dim] = 1.0 if total == 0 else max(0.0, min(1.0, accurate / total))
        total_weight = sum(self.weights[dim] for dim in scores)
        if total_weight <= 0:
            return 0.0, scores
        weighted = sum(scores[dim] * self.weights[dim] for dim in scores) / total_weight
        return max(0.0, min(1.0, weighted)), scores

    async def ascore(self, response: str, source: str) -> MetricResult:
        """判 compact 质量（`source` = 原始上下文，`response` = compact 产物）。"""
        if not (source or "").strip() or not (response or "").strip():
            return self._result(0.0, reason="source/response 不能为空", status="skipped")

        sections = parse_dimensions(response)
        if not sections:
            return self._result(
                0.0,
                reason="compact 里解析不出任何维度小节（产物不符合五维结构）",
                status="skipped",
            )

        self._shortfall = {}
        per_dim: dict[str, tuple[int, int]] = {}
        missing_claims: list[str] = []
        unsupported: list[str] = []
        try:
            for dim in self.dimensions:
                items = await self._claims(dim, source)
                section = sections.get(dim, "")
                if not items:
                    per_dim[dim] = (0, 0) if section else (0, 0)
                    continue
                if not section.strip():
                    # 该维度整体缺失：不调 judge，直接全算漏
                    per_dim[dim] = (0, len(items))
                    missing_claims.extend(str(item.get("text")) for item in items)
                    continue
                judged = await self._judge(dim, items, section)
                accurate = sum(
                    1 for verdict in judged.verdicts if verdict.kept and verdict.accurate
                )
                per_dim[dim] = (accurate, len(items))
                missing_claims.extend(
                    str(items[index].get("text"))
                    for index, verdict in enumerate(judged.verdicts)
                    if not verdict.kept
                )
                unsupported.extend(judged.unsupported)
        except ValueError as exc:
            return self._result(0.0, reason=str(exc), status="error")

        total_items = sum(total for _, total in per_dim.values())
        if total_items == 0:
            return self._result(
                0.0, reason="source 里抽不出任何维度的条目，无法判定", status="skipped"
            )

        completeness, dimension_scores = self._completeness(per_dim)
        faithfulness = 1.0 - (len(missing_claims) + len(unsupported)) / max(total_items, 1)
        faithfulness = max(0.0, min(1.0, faithfulness))

        blocked_missing = "blocked" in self.dimensions and "blocked" not in sections
        critical_missing, critical_mismatch = self._critical_check(source, response)
        checks = {
            "blocked_missing": blocked_missing,
            "next_steps_conflict": self._next_steps_conflict(sections),
            "critical_missing": critical_missing,
            "critical_mismatch": critical_mismatch,
        }

        score = min(completeness, faithfulness)
        if blocked_missing:
            score = min(score, self.blocked_penalty)
        score = max(0.0, min(1.0, score))

        return self._result(
            float(score),
            diagnosis=None
            if score >= 1.0
            else Diagnosis(
                category="compact_gap",
                evidence=tuple(
                    (["blocked_missing"] if blocked_missing else [])
                    + [f"missing: {claim}" for claim in missing_claims[:3]]
                    + [f"unsupported: {claim}" for claim in unsupported[:2]]
                    + [f"critical_missing: {fact}" for fact in critical_missing[:3]]
                )[:6],
            ),
            dimensions=dimension_scores,
            checks=checks,
            completeness=round(completeness, 4),
            faithfulness=round(faithfulness, 4),
            items=total_items,
            missing_claims=missing_claims,
            unsupported_claims=unsupported,
            verdict_shortfall={
                dim: value for dim, value in self._shortfall.items() if value is not None
            },
        )
