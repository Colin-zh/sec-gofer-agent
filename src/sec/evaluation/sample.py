"""评估样本数据模型：与 ragas 对齐（SingleTurnSample / MultiTurnSample / EvaluationDataset）。

字段名与 ragas `dataset_schema.py` 逐字一致；容器用 sec 的 frozen dataclass
（ragas 用 pydantic），语义等价：`to_dict()` 产出 exclude-None 的列字典，
供 runner 内省 `Metric.ascore` 签名后取列。

设计文档：docs/notes/SecGoferAgent/evaluation/指标清单.md
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import TYPE_CHECKING, Any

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
