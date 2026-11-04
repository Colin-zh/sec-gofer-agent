"""评估数据集。

定义用例（输入任务、期望行为、评分元数据）及其加载方式（本地文件 / 代码内声明）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class Case:
    """一个评估用例。"""

    id: str
    task: str
    expected: str | None = None  # 期望输出（可空 = 只检查行为约束）
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Dataset:
    """一组用例。"""

    name: str
    cases: tuple[Case, ...] = ()
