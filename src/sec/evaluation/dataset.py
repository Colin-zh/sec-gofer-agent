"""评估数据集：静态期望（`Case`）vs 动态结果（`CaseRun`）。

**必须分开**（见 docs/notes/SecGoferAgent/evaluation/dataset.md）：

| | `Case` | `CaseRun` |
| --- | --- | --- |
| 谁产生 | 人 | `run_case()` 跑出来 |
| 能否进版本库 | ✅ | ❌（含 `ModelCallRecord`） |
| 生命周期 | 数据集 | 一次评估 |
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sec.llm.calls import ModelCallRecord


__all__ = ["Case", "CaseRun", "Dataset"]


@dataclass(frozen=True, slots=True)
class Case:
    """一个评估用例 —— **静态期望**（人写的，可进 git）。"""

    id: str
    task: str  # 交给 Agent 的输入
    expected: str | None = None  # 期望输出（None = 只检查行为约束）
    expected_tools: tuple[str, ...] = ()  # 期望调用的工具名
    context: tuple[str, ...] = ()  # goldens 检索上下文（RAG 指标用）
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise ValueError("Case.id must be nonempty")
        if not self.task.strip():
            raise ValueError(f"Case {self.id!r}: task must be nonempty")


@dataclass(frozen=True, slots=True)
class CaseRun:
    """一个用例的**动态结果**（跑出来的，每次不同）。"""

    case: Case
    output: str = ""
    tool_calls: tuple[str, ...] = ()  # 实际调用了哪些工具（按顺序，含重复）
    retrieval_context: tuple[str, ...] = ()  # 实际检索到的证据文本（RAG 指标用）
    model_calls: tuple[ModelCallRecord, ...] = ()
    duration_ms: float = 0.0
    error: str | None = None  # 跑挂了（不是分数低）

    @property
    def failed(self) -> bool:
        """运行失败（区别于「分数低」）。"""
        return self.error is not None


@dataclass(frozen=True, slots=True)
class Dataset:
    """一组用例。"""

    name: str
    cases: tuple[Case, ...] = ()

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("Dataset.name must be nonempty")
        ids = [c.id for c in self.cases]
        if len(set(ids)) != len(ids):
            raise ValueError(f"Dataset {self.name!r}: duplicate case ids")
