"""NoiseSensitivity：检索里的噪声有没有把回答带歪（对齐 ragas 同名指标，**越低越好**）。

它只关心**错误陈述**：先定「回答里哪些陈述是错的」（拿 reference 判），再看这些错句是被
**相关证据**支撑、还是被**无关证据**支撑。

```text
1. 拆 reference → gt_statements          (1 次)
2. 拆 response  → ans_statements         (1 次)
3. 每条 context：
     a. gt_statements  能否被它支撑        (1 次)
     b. ans_statements 能否被它支撑        (1 次)
4. ans_statements 能否被 reference 支撑   (1 次)
   → 共 2N + 3 次
```

三个矩阵（与上游同构）：

| 矩阵 | 形状 | 含义 |
| --- | --- | --- |
| `retrieved2ground_truth` | gt 陈述 × context | 哪条金标陈述被哪条 context 支撑 |
| `retrieved2answer` | ans 陈述 × context | 哪条回答陈述被哪条 context 支撑 |
| `ground_truth2answer` | ans 陈述 | 哪条回答陈述被金标支撑（`False` = 错） |

```python
incorrect = ~ground_truth2answer
relevant_retrieved = any over gt statements        # 该 context 支撑了 ≥1 条金标 → 「相关」
relevant_faithful  = any(relevant context 支撑该句)  # 每个回答陈述

mode="relevant"  : mean(relevant_faithful & incorrect)          # 错句被「相关证据」支撑
mode="irrelevant": mean(irrelevant_faithful & ~relevant & incorrect)  # 错句**仅**被噪声支撑
```

两者都是 **0 最好**：0 = 噪声完全没影响，1 = 每个错句都能追溯到对应类型的噪声。

提示词**与 `Faithfulness` 完全同一套**（上游就是复用 statement generator + NLI），
所以直接引用 `faithfulness/prompts/{statements,verdicts_binary}.md`，不复制文本。

设计文档：docs/notes/SecGoferAgent/evaluation/指标详解.md
"""

from __future__ import annotations

import typing as t
from dataclasses import dataclass, field
from pathlib import Path

from sec.evaluation.metrics._llm import ask
from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.llm.calls import CallKind
from sec.llm.judge import EvalModeName, LLMJudge, SystemOneProvider, judge_and_provider
from sec.prompt import PromptDoc, from_dict, parse_json

if t.TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["NoiseSensitivity"]

#: 与 `Faithfulness` 共用同一套提示词（上游同样是复用），不复制文本。
_FAITHFULNESS_PROMPTS = Path(__file__).resolve().parents[1] / "faithfulness" / "prompts"


@dataclass
class _StatementsOut:
    statements: list[str] = field(default_factory=list)


@dataclass
class _Verdict:
    statement: str = ""
    reason: str = ""
    verdict: int = 0


@dataclass
class _VerdictsOut:
    statements: list[_Verdict] = field(default_factory=list)


class NoiseSensitivity(Metric):
    """噪声敏感度：错误陈述里有多少是被（相关 / 无关）检索证据带出来的。

    解决什么问题：**同一批检索，噪声有没有污染回答**。它不像 `Faithfulness` 只看「有没有依据」，
    而是把「错话」挑出来，再分清这些错话是被**对证据误用**还是被**噪声**带歪。

    Steps:

    1. 拆 `reference` 与 `response` 成原子陈述（各 1 次调用）
    2. 对每条 context：判金标陈述与回答陈述是否被它支撑（各 1 次 → 2N 次）
    3. 判回答陈述是否被 `reference` 支撑（1 次）
    4. 按 `mode` 算「错句中有多少被该类证据支撑」的均值

    调用次数 = **2N + 3**（N = 检索上下文条数）。

    Usage:

    ```python
    from sec.evaluation.metrics import NoiseSensitivity
    from sec.llm.providers import resolve_provider

    provider = resolve_provider()
    metric = NoiseSensitivity(llm_provider=provider)          # mode="relevant" 默认
    result = await metric.ascore(
        user_input="退款要多久？",
        response="退款 30 天到账。",            # 错话
        reference="退款 3 个工作日到账。",
        retrieved_contexts=("会员积分规则：消费 1 元积 1 分。",),   # 噪声
    )
    print(result.value, result.status)          # 噪声带歪了 → 分数高（越低越好）
    ```

    Attributes:

    - `mode`：`"relevant"`（错句被**相关**证据支撑）或 `"irrelevant"`（**仅**被噪声支撑）
    - `lower_is_better`：恒为 `True`——**分数越低越好**
    - `statement_prompt` / `verdicts_prompt`：与 `Faithfulness` 共用的两份提示词
    - `judge`：Jev 时逐条 `noul`（拆陈述仍走 LLM）
    - `threshold`：通过阈值，默认 `0.5`（**上限**：≤ 阈值才算通过）

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 缺 `user_input` / `response` / `reference` / 检索上下文 | `skipped`（上游抛错） |
    | 拆不出陈述（任一侧） | `skipped` |
    | verdict 数量与陈述数不符 / 非 0/1 / 非 JSON | `error` |
    """

    lower_is_better = True

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
        mode: t.Literal["relevant", "irrelevant"] = "relevant",
        name: str = "noise_sensitivity",
        threshold: float | None = None,
    ) -> None:
        """初始化噪声敏感度指标。

        Parameters:

        - `llm_provider`：主模型。`None` → 从 `settings` / `current_settings()` 现造
        - `system_one_provider`：Jev 判官。给了它即隐含 `eval_mode="system_one"`；
          只接管 NLI（拆陈述仍走 LLM）
        - `eval_mode`：判定后端，`"llm"`（默认）/ `"hybrid"` / `"system_one"`
        - `settings`：显式配置；`None` → `current_settings()`
        - `mode`：`"relevant"`（默认）/ `"irrelevant"`，决定分母里放到哪一类证据上
        - `name`：报告里的指标名，默认 `"noise_sensitivity"`
        - `threshold`：通过阈值，默认 `0.5`（**越低越好**，≤ 阈值算通过）

        Raises:

        - `ValueError`：`mode` 不是 `relevant` / `irrelevant`
        """
        if mode not in ("relevant", "irrelevant"):
            raise ValueError(f"mode 只能是 'relevant' / 'irrelevant'，收到 {mode!r}")
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        self.mode = mode
        self.name = name
        self._init_threshold(threshold, 0.5)
        self.statement_prompt = PromptDoc.load("statements", base=_FAITHFULNESS_PROMPTS)
        self.verdicts_prompt = PromptDoc.load("verdicts_binary", base=_FAITHFULNESS_PROMPTS)

    async def ascore(
        self,
        user_input: str,
        response: str,
        reference: str,
        retrieved_contexts: tuple[str, ...],
    ) -> MetricResult:
        contexts = self._texts(retrieved_contexts)
        if not (user_input and response and reference and contexts):
            return self._result(
                0.0,
                reason="缺 user_input / response / reference / 检索上下文，不适用",
                status="skipped",
            )

        gt = await self._statements(user_input, reference)
        ans = await self._statements(user_input, response)
        if not gt or not ans:
            return self._result(
                0.0,
                reason="拆不出金标/回答的陈述，无法判断噪声影响",
                status="skipped",
            )

        gt_vs_ctx: list[list[int]] = []
        ans_vs_ctx: list[list[int]] = []
        for context in contexts:
            gt_vs_ctx.append(await self._nli(context, gt))
            ans_vs_ctx.append(await self._nli(context, ans))
        gt_vs_ans = await self._nli(reference, ans)

        flags = self._compute(gt_vs_ctx, ans_vs_ctx, gt_vs_ans)
        score = sum(flags) / len(flags)
        blamed = tuple(s for s, hit in zip(ans, flags, strict=False) if hit)
        return self._result(
            score,
            reason=(
                f"{len(blamed)}/{len(ans)} 条错误陈述与"
                + ("相关证据" if self.mode == "relevant" else "噪声证据")
                + "有关"
                + (f"：{'；'.join(blamed[:3])}" if blamed else "")
            ),
            statements=tuple(ans),
            ground_truth_statements=tuple(gt),
            blamed=blamed,
            mode=self.mode,
        )

    def _compute(
        self,
        gt_vs_ctx: list[list[int]],
        ans_vs_ctx: list[list[int]],
        gt_vs_ans: list[int],
    ) -> list[bool]:
        """与上游完全同构的矩阵运算（`retrieved2*` 的转置形状见模块 docstring）。"""
        n_ctx = len(gt_vs_ctx)
        # 每条 context 是否「相关」= 支撑了 ≥1 条金标陈述
        relevant_retrieved = [
            any(gt_vs_ctx[c][s] for s in range(len(gt_vs_ctx[c]))) for c in range(n_ctx)
        ]
        # 每条回答陈述是否被「相关 context」支撑
        relevant_faithful = [
            any(relevant_retrieved[c] and ans_vs_ctx[c][s] for c in range(n_ctx))
            for s in range(len(ans_vs_ctx[0]))
        ]
        incorrect = [not bool(v) for v in gt_vs_ans]

        if self.mode == "irrelevant":
            irrelevant_faithful = [
                any((not relevant_retrieved[c]) and ans_vs_ctx[c][s] for c in range(n_ctx))
                for s in range(len(ans_vs_ctx[0]))
            ]
            # 互斥：同时被相关证据支撑的不算「仅被噪声带歪」
            irrelevant_faithful = [
                irr and not rel
                for irr, rel in zip(irrelevant_faithful, relevant_faithful, strict=False)
            ]
            return [irr and bad for irr, bad in zip(irrelevant_faithful, incorrect, strict=False)]
        return [rel and bad for rel, bad in zip(relevant_faithful, incorrect, strict=False)]

    async def _statements(self, question: str, text: str) -> list[str]:
        raw = await ask(
            self.llm_provider,
            self.statement_prompt.render(question=question, answer=text, output=_StatementsOut),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"陈述拆解输出不是合法 JSON：{str(raw)[:60]!r}")
        return [s.strip() for s in from_dict(_StatementsOut, data).statements if s.strip()]

    async def _nli(self, context: str, statements: list[str]) -> list[int]:
        """逐条判「能否由 context 直接推断」；数量不符 / 非法值 → error。"""
        if isinstance(self.judge, LLMJudge):
            raw = await ask(
                self.llm_provider,
                self.verdicts_prompt.render(
                    context=context,
                    statements=statements,
                    evidence_note="",
                    output=_VerdictsOut,
                ),
            )
            data = parse_json(raw)
            if data is None:
                raise ValueError(f"NLI 输出不是合法 JSON：{str(raw)[:60]!r}")
            items = from_dict(_VerdictsOut, data).statements
            if len(items) != len(statements):
                raise ValueError(f"verdict 数量 {len(items)} 与陈述数 {len(statements)} 不一致")
            out: list[int] = []
            for item in items:
                if item.verdict not in (0, 1):
                    raise ValueError(f"verdict 只能是 0/1，收到 {item.verdict!r}")
                out.append(int(item.verdict))
            return out

        questions = {
            f"s{i}": {
                "type": "noul",
                "instructions": f"陈述「{statement}」能否由 context 直接推断出来？",
                "criteria": {"true": "能直接推断", "false": "不能直接推断"},
            }
            for i, statement in enumerate(statements)
        }
        answers = await self.judge.decide({"context": context, "claims": statements}, questions)
        out = []
        for i in range(len(statements)):
            entry = answers.get(f"s{i}")
            if entry is None:
                raise ValueError(f"Jev 判定结果缺 s{i}：{sorted(answers)}")
            out.append(1 if float(entry["noul"]) >= 0.5 else 0)
        return out
