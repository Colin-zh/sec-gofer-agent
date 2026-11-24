"""跑前校验：指标所需列是否被样本覆盖 + 样本类型是否匹配。

**为什么需要它**：`runner._score` 是「内省 `required_columns()` → 从列字典按名取值 →
`None` 也照传」。于是三类**数据集配置错误**会伪装成「指标失败」混进报告：

| 错误 | 现在的表现 |
| --- | --- |
| 数据集漏填 `reference` | 指标拿到 `None` → `status="error"` 或静默 0 分 |
| 指标列名写错（`userinput`） | 永远取到 `None` → 永远 0 分，没人发现 |
| 单轮指标配多轮样本 | 指标拿 tuple 当 str 用 → 崩在指标内部 |

所以 `evaluate()` / `run_sample()` 入口先跑本模块，**直接抛 `ValueError`**——
配置错就在入口炸，不要让它变成一条 `status="error"` 的指标结果。

设计文档：docs/notes/SecGoferAgent/ragas借鉴规划.md（⑦）
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import fields
from typing import TYPE_CHECKING, Any

from sec.evaluation.sample import ConversationalTestCase, LLMTestCase

if TYPE_CHECKING:
    from sec.evaluation.metrics.base import Metric

__all__ = [
    "ALL_COLUMNS",
    "LIST_COLUMNS",
    "MULTI_COLUMNS",
    "RUNTIME_FILLED",
    "SINGLE_COLUMNS",
    "remap_columns",
    "validate_metrics",
]

SINGLE_COLUMNS = frozenset(f.name for f in fields(LLMTestCase))
MULTI_COLUMNS = frozenset(f.name for f in fields(ConversationalTestCase))
ALL_COLUMNS = SINGLE_COLUMNS | MULTI_COLUMNS

LIST_COLUMNS = frozenset(
    {
        "retrieved_contexts",
        "reference_contexts",
        "tools_called",
        "reference_tool_calls",
        "reference_topics",
        "multi_responses",
        "tags",
        "turns",
    }
)
"""元组/列表型列——CSV 里是分隔符连接的字符串，读回来要切。"""

RUNTIME_FILLED = frozenset({"response", "retrieved_contexts"})
"""由 `run_sample()` **跑完**才填的列，输入样本允许空。

这两个列不可能出现在 input 里（`response` 是被测 agent 的产出，
`retrieved_contexts` 是运行期从 `RETRIEVE_COMPLETED` 事件收集的），
所以单轮样本的校验要放行；多轮样本是**预录会话**，不受此豁免。
"""


def validate_metrics(
    samples: Iterable[LLMTestCase | ConversationalTestCase],
    metrics: Sequence[Metric],
    *,
    allow_runtime: bool = True,
) -> None:
    """校验「这批样本能不能喂这批指标」，不合规抛 `ValueError`（含样本序号与缺哪列）。

    Args:
        samples: 待评估样本。
        metrics: 要跑的指标。
        allow_runtime: 单轮样本是否放行 `RUNTIME_FILLED`（默认放行；
            直接给**已填好**的样本打分时传 `False` 更严格）。

    Raises:
        ValueError: 指标声明了不存在的列 / 样本类型不匹配 / 样本缺指标所需的列。
    """
    if not metrics:
        return
    _check_duplicate_names(metrics)
    _check_column_names(metrics)

    for index, sample in enumerate(samples):
        multi = isinstance(sample, ConversationalTestCase)
        kind = "multi" if multi else "single"
        present = set(sample.to_dict())
        for metric in metrics:
            wanted = metric.sample_type
            if wanted is not None and wanted != kind:
                raise ValueError(
                    f"样本 #{index}: 指标 {metric.name} 只支持 {wanted} 轮样本，"
                    f"但拿到的是 {kind} 轮（{type(sample).__name__}）"
                )
            need = set(metric.required_columns()) - set(metric.optional_columns())
            if not multi and allow_runtime:
                need -= RUNTIME_FILLED
            if metric.requires_trace and getattr(sample, "trace", None) is None:
                raise ValueError(
                    f"样本 #{index}: 指标 {metric.name} 需要 trace（轨迹指标），"
                    f"但 {type(sample).__name__}.trace 为 None"
                )
            turn_need = set(metric.turn_columns())
            if turn_need:
                if not multi:
                    raise ValueError(
                        f"样本 #{index}: 指标 {metric.name} 需要 Turn 字段 {sorted(turn_need)}，"
                        f"但拿到的是单轮样本"
                    )
                available = {
                    field.name
                    for turn in sample.turns
                    for field in fields(turn)
                    if getattr(turn, field.name) is not None
                }
                missing_turn = sorted(turn_need - available)
                if missing_turn:
                    raise ValueError(
                        f"样本 #{index}: 指标 {metric.name} 需要 Turn 字段 {missing_turn}，"
                        f"但这批会话里一个都没有（如「没有检索线索，TurnFaithfulness 跑不了」）"
                    )
            missing = sorted(need - present)
            if missing:
                raise ValueError(
                    f"样本 #{index}: 指标 {metric.name} 需要列 {sorted(need)}，"
                    f"缺 {missing}（{type(sample).__name__}.to_dict() 里没有）"
                )


def remap_columns(
    columns: Mapping[str, Any],
    mapping: Mapping[str, str],
) -> dict[str, Any]:
    """把自定义列名搬成标准列名（`{源列: 目标列}`）。

    只填**目标列为空**的槽位（不覆盖已有值）；源列不存在就跳过。
    用于把 CSV / JSON 行对齐到 `LLMTestCase` 的列名。

    ```python
    remap_columns({"问题": "怎么退款", "response": "7 天无理由"},
                  {"问题": "user_input"})
    # → {"user_input": "怎么退款", "response": "7 天无理由"}
    ```
    """
    out = dict(columns)
    for src, dst in mapping.items():
        if src not in out or src == dst:
            continue
        if out.get(dst) is not None:
            continue
        out[dst] = out.pop(src)
    return out


def _check_duplicate_names(metrics: Sequence[Metric]) -> None:
    """指标名必须唯一（报告按 name 聚合，重名会合并成一行、看不出谁失败）。"""
    from collections import Counter

    counts = Counter(getattr(m, "name", type(m).__name__) for m in metrics)
    duplicated = sorted(name for name, count in counts.items() if count > 1)
    if duplicated:
        raise ValueError(
            f"指标名字必须唯一，重复：{', '.join(duplicated)}"
            "（同类指标用 name= 区分，例如 name='agent_goal_accuracy_without_referenceerence'）"
        )


def _check_column_names(metrics: Sequence[Metric]) -> None:
    """指标声明的列必须是样本真实存在的列（抓 `userinput` 这类拼写错误）。"""
    for metric in metrics:
        unknown = sorted(set(metric.required_columns()) - ALL_COLUMNS)
        if unknown:
            raise ValueError(
                f"指标 {_name(metric)} 声明了未知列 {unknown}；"
                f"合法列见 LLMTestCase / ConversationalTestCase"
            )


def _name(metric: Metric) -> str:
    return getattr(metric, "name", type(metric).__name__)
