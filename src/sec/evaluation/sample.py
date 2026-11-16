"""评估样本数据模型：与 ragas 对齐（SingleTurnSample / MultiTurnSample / EvaluationDataset）。

字段名与 ragas `dataset_schema.py` 逐字一致；容器用 sec 的 frozen dataclass
（ragas 用 pydantic），语义等价：`to_dict()` 产出 exclude-None 的列字典，
供 runner 内省 `Metric.ascore` 签名后取列。

设计文档：docs/notes/SecGoferAgent/evaluation/指标清单.md
"""

from __future__ import annotations

import random
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, fields
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from sec.llm.calls import ModelCallRecord

__all__ = [
    "AIMessage",
    "EvaluationDataset",
    "HumanMessage",
    "MultiTurnSample",
    "SampleRun",
    "SingleTurnSample",
    "ToolCall",
    "ToolMessage",
]


# ── ragas 对齐的消息类型（ragas `messages.py`）──────────────────


@dataclass(frozen=True, slots=True)
class ToolCall:
    """一次工具调用（ragas `messages.ToolCall`）。"""

    name: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class HumanMessage:
    content: str
    type: str = "human"


@dataclass(frozen=True, slots=True)
class ToolMessage:
    content: str
    type: str = "tool"


@dataclass(frozen=True, slots=True)
class AIMessage:
    content: str = ""
    type: str = "ai"
    tool_calls: tuple[ToolCall, ...] = ()


# ── 样本 ────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class SingleTurnSample:
    """单轮评估样本。列名与 ragas `SingleTurnSample` 一致。"""

    user_input: str | None = None
    response: str | None = None
    retrieved_contexts: tuple[str, ...] | None = None
    reference_contexts: tuple[str, ...] | None = None
    retrieved_context_ids: tuple[str | int, ...] | None = None
    reference_context_ids: tuple[str | int, ...] | None = None
    reference: str | None = None
    rubric: dict[str, str] | None = None
    multi_responses: tuple[str, ...] | None = None

    def to_dict(self) -> dict[str, Any]:
        """排除 None 的列字典（ragas `BaseSample.to_dict` 同款语义）。"""
        return {
            f.name: getattr(self, f.name) for f in fields(self) if getattr(self, f.name) is not None
        }


@dataclass(frozen=True, slots=True)
class MultiTurnSample:
    """多轮评估样本（agent / tool / topic 指标）。列名与 ragas 一致。"""

    user_input: tuple[HumanMessage | AIMessage | ToolMessage, ...]
    reference: str | None = None
    reference_tool_calls: tuple[ToolCall, ...] | None = None
    rubric: dict[str, str] | None = None
    reference_topics: tuple[str, ...] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            f.name: getattr(self, f.name) for f in fields(self) if getattr(self, f.name) is not None
        }


@dataclass(frozen=True, slots=True)
class EvaluationDataset:
    """一组评估样本（ragas 同名）。"""

    name: str
    samples: tuple[SingleTurnSample | MultiTurnSample, ...] = ()

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("EvaluationDataset.name must be nonempty")

    def __len__(self) -> int:
        return len(self.samples)

    @classmethod
    def from_rows(
        cls,
        name: str,
        rows: Iterable[Mapping[str, Any]],
        *,
        column_map: Mapping[str, str] | None = None,
        kind: Literal["single", "multi"] = "single",
    ) -> EvaluationDataset:
        """从「列字典」构造数据集（CSV / JSON 行可以直接进来）。

        `column_map` 把自定义列名映射到标准列名（`{"问题": "user_input"}`）。
        未声明的列**直接报错**——防止拼写错误静默丢数据。

        `kind="multi"` 时 `user_input` 必须是 `HumanMessage` / `AIMessage` /
        `ToolMessage` 实例的列表（不做 dict → 消息的隐式转换）。
        """
        from sec.evaluation.validation import (
            ALL_COLUMNS,
            MULTI_COLUMNS,
            SINGLE_COLUMNS,
            remap_columns,
        )

        known = MULTI_COLUMNS if kind == "multi" else SINGLE_COLUMNS
        sample_cls: type[SingleTurnSample] | type[MultiTurnSample] = (
            MultiTurnSample if kind == "multi" else SingleTurnSample
        )
        out: list[SingleTurnSample | MultiTurnSample] = []
        for index, row in enumerate(rows):
            columns = remap_columns(row, column_map or {})
            unknown = sorted(set(columns) - ALL_COLUMNS)
            if unknown:
                raise ValueError(f"第 {index} 行: 未知列 {unknown}（合法列 {sorted(known)}）")
            out.append(sample_cls(**{k: _coerce_list(v) for k, v in columns.items()}))
        return cls(name, tuple(out))

    def split(
        self,
        test_size: float = 0.2,
        *,
        seed: int = 42,
        stratify_key: str | None = None,
    ) -> tuple[EvaluationDataset, EvaluationDataset]:
        """拆成 `(train, test)`（ragas `DataTable.train_test_split` 的等价物）。

        `seed` 固定 → 同一数据集永远拆出同样两份。**校准集拆分、合成集分家
        都靠这个**，不可复现的拆分会让 κ / pass_rate 变成噪声。

        `stratify_key` 传样本字段名（如 `"reference"`）做分层，保证长尾类别
        两边都出现；不传则随机拆。

        Raises:
            ValueError: `test_size` 不在 `(0, 1)` 内。
        """
        if not 0.0 < test_size < 1.0:
            raise ValueError("test_size must be in (0, 1)")

        total = len(self.samples)
        if total < 2:
            return self, type(self)(f"{self.name}@test", ())

        rng = random.Random(seed)
        wanted = max(1, round(total * test_size))
        test_idx: set[int]

        if stratify_key is None:
            indices = list(range(total))
            rng.shuffle(indices)
            test_idx = set(indices[: min(total - 1, wanted)])
        else:
            buckets: dict[Any, list[int]] = {}
            for i, sample in enumerate(self.samples):
                buckets.setdefault(getattr(sample, stratify_key, None), []).append(i)
            test_idx = set()
            for key in sorted(buckets, key=repr):
                group = buckets[key]
                rng.shuffle(group)
                # 单元素层不拆（拆了 train 或 test 就空了）
                take = max(0, min(len(group) - 1, round(len(group) * test_size)))
                test_idx.update(group[:take])
            if not test_idx:
                test_idx = {rng.randrange(total)}

        train = tuple(s for i, s in enumerate(self.samples) if i not in test_idx)
        test = tuple(s for i, s in enumerate(self.samples) if i in test_idx)
        return type(self)(self.name, train), type(self)(f"{self.name}@test", test)


@dataclass(frozen=True, slots=True)
class SampleRun:
    """跑一次 Agent 的产物：填好的样本 + 动态元数据（ragas 没有的扩展）。"""

    sample: SingleTurnSample
    conversation: MultiTurnSample | None = None
    model_calls: tuple[ModelCallRecord, ...] = ()
    duration_ms: float = 0.0
    error: str | None = None

    @property
    def failed(self) -> bool:
        """运行失败（区别于「分数低」）。"""
        return self.error is not None


def _coerce_list(value: Any) -> Any:
    """列字典里的 list 转 tuple（`from_rows` 用：JSON / CSV 只给得出 list）。"""
    if isinstance(value, list):
        return tuple(value)
    return value
