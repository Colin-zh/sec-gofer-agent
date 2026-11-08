"""维护的数据契约：一次维护 / 单个 turn / 失败。

`Memory.maintain` 的**执行**在 `api.py`；本模块只放它产生的结构。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sec.cognition.memory.consolidation import ConsolidationResult
from sec.exceptions.errors import SecError

_MAX_EPISODE_CHARS = 8000  # 超长消息分段阈值（字符，约 4000 token，对齐 embedding 输入上限）


@dataclass(frozen=True, slots=True)
class MaintenanceTurnResult:
    """单个完整 turn 已提交的索引和整理明细。"""

    start_entry_id: str
    end_entry_id: str
    indexed: int
    consolidation: ConsolidationResult


@dataclass(frozen=True, slots=True)
class MaintenanceResult:
    """本次维护的来源范围、已提交结果与显式失败信息。"""

    session_id: str
    scope: str
    turns: tuple[MaintenanceTurnResult, ...] = ()
    status: Literal["ok", "failed"] = "ok"
    failed_entry_id: str | None = None
    stage: str | None = None
    error: str | None = None


class MemoryMaintenanceError(SecError):
    """维护中止；result 保留此前成功提交的 turn，cause 保留原异常。"""

    def __init__(self, result: MaintenanceResult) -> None:
        self.result = result
        super().__init__(result.error)
