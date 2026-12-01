"""ContextEntityRecall：reference 里的实体有多少出现在检索上下文里（对齐 ragas 同名指标）。

符号先定义清楚（后面只用这两个）：

| 符号 | 含义 |
| --- | --- |
| `GN` | **金标**（`reference`）里抽出的实体集合 |
| `CN` | **检索内容**（所有 contexts 拼起来）里抽出的实体集合 |

```text
score = |GN ∩ CN| ÷ |GN|
        └ 两边都出现的实体 ┘   └ 金标实体的总数 ┘
```

也就是「金标里的实体，有百分之多少在检索内容里也出现了」（0~1，越高越好）。

**2 次调用**（各抽一次实体）+ 纯集合运算。与 `ContextRecall` 的分工：

| | 判定单位 | 分母 | 抓什么 |
| --- | --- | --- | --- |
| `ContextRecall` | reference 的**每句** | 句子数 | 整条信息没检索到 |
| `ContextEntityRecall` | reference 的**每个实体** | 实体数 | 关键实体（人名/日期/金额）没检索到 |

实体集合是**精确字符串**比较（大小写敏感、不做归一）——与上游 1:1。所以 `巴黎` 与 `Paris`
互不相认；这是上游的已知粗糙点，我们不在指标里偷偷改它（要归一请在上游抽取侧解决）。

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
from sec.llm.judge import judge_and_provider
from sec.prompt import PromptDoc, from_dict, parse_json

if t.TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["ContextEntityRecall"]

_PROMPTS = Path(__file__).resolve().parent / "prompts"


@dataclass
class _EntitiesOut:
    entities: list[str] = field(default_factory=list)


class ContextEntityRecall(Metric):
    """实体召回：金标里的关键实体，有多少出现在检索上下文里。

    解决什么问题：**关键实体有没有漏**——比 `ContextRecall` 更粗，
    而且能直接点名「缺了哪个实体」。它不看句子结构、不看因果/条件/否定。

    成本上并不总是更省：本指标固定 **2 次调用**（各抽一次实体），而 `ContextRecall`
    在 LLM 后端只用 **1 次**（拆句 + 归因合一）。只有在 Jev 后端、且金标句子较多时
    （`ContextRecall` 需要 N 次逐句 `noul`）它才更便宜。判定环节本身是纯集合运算。

    Steps:

    1. 从 `reference` 抽实体（1 次调用，ragas 的 3 个示例）
    2. 从「所有 `retrieved_contexts` 拼起来」抽实体（1 次调用）
    3. `score = |CN ∩ GN| ÷ |GN|`（精确字符串集合，大小写敏感）

    Usage:

    ```python
    from sec.evaluation.metrics import ContextEntityRecall
    from sec.llm.providers import resolve_provider

    provider = resolve_provider()
    metric = ContextEntityRecall(llm_provider=provider)     # 2 次调用
    result = await metric.ascore(
        reference="埃菲尔铁塔位于法国巴黎，于 1889 年完工。",
        retrieved_contexts=("埃菲尔铁塔位于巴黎。",),
    )
    print(result.value, result.traces["missing"])           # 缺 "法国" / "1889"
    ```

    Attributes:

    - `prompt`：实体抽取提示词（ragas `ExtractEntitiesPrompt` 的中文版，含 3 个示例）
    - `judge`：报告里的 `backend` 取自它（本指标没有判定点，恒为 LLM 路径）
    - `threshold`：通过阈值，默认 `0.5`

    Contract:

    | 情况 | 结果 |
    | --- | --- |
    | 缺 `reference` / 没有检索上下文 | `skipped` |
    | `reference` 抽不出实体（`|GN| = 0`） | `skipped`（上游返回 0） |
    | 输出不是合法 JSON | `error` |
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        *,
        settings: Settings | None = None,
        name: str = "context_entity_recall",
        threshold: float | None = None,
    ) -> None:
        """初始化实体召回指标。

        Parameters:

        - `llm_provider`：主模型（两次实体抽取都用它）。`None` → 从 `settings` /
          `current_settings()` 现造
        - `settings`：显式配置；`None` → `current_settings()`
        - `name`：报告里的指标名，默认 `"context_entity_recall"`
        - `threshold`：通过阈值，默认 `0.5`
        """
        self.llm_provider, self.judge = judge_and_provider(
            llm_provider, settings=settings, kind=CallKind.EVALUATION_JUDGE
        )
        self.name = name
        self._init_threshold(threshold, 0.5)
        self.prompt = PromptDoc.load("entities", base=_PROMPTS)

    async def ascore(
        self,
        reference: str,
        retrieved_contexts: tuple[str, ...],
    ) -> MetricResult:
        contexts = self._texts(retrieved_contexts)
        if not reference or not contexts:
            return self._result(0.0, reason="缺 reference / 检索上下文，不适用", status="skipped")

        reference_entities = set(await self._extract(reference))
        if not reference_entities:
            return self._result(
                0.0,
                reason="reference 里抽不出实体，无法计算召回",
                status="skipped",
                reference_entities=(),
                matched_entities=(),
                missing=(),
            )
        context_entities = set(await self._extract("\n".join(contexts)))

        hit = reference_entities & context_entities
        score = len(hit) / len(reference_entities)
        missing = tuple(sorted(reference_entities - context_entities))
        return self._result(
            score,
            reason=(
                f"{len(hit)}/{len(reference_entities)} 个金标实体出现在检索内容里"
                if not missing
                else f"缺 {len(missing)}/{len(reference_entities)} 个金标实体："
                + "、".join(missing[:5])
            ),
            reference_entities=tuple(sorted(reference_entities)),
            matched_entities=tuple(sorted(hit)),
            missing=missing,
        )

    async def _extract(self, text: str) -> list[str]:
        raw = await ask(
            self.llm_provider,
            self.prompt.render(text=text, output=_EntitiesOut),
        )
        data = parse_json(raw)
        if data is None:
            raise ValueError(f"实体抽取输出不是合法 JSON：{str(raw)[:60]!r}")
        return [item.strip() for item in from_dict(_EntitiesOut, data).entities if item.strip()]
