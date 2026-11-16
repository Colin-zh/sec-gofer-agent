"""指标输出校验器：对齐 ragas `validators.py`。

按 `allowed_values` 的类型区分三类输出，校验结果是否合法：
- `list[str]` → 离散（结果必须在枚举内）
- `tuple[float, float] | range` → 数值（结果必须在区间内）
- `int` → 排序（结果必须是该长度的列表）
"""

from __future__ import annotations

import typing as t

__all__ = [
    "AllowedValuesType",
    "DiscreteValidator",
    "NumericValidator",
    "RankingValidator",
    "get_validator_for_allowed_values",
]

AllowedValuesType = list[str] | tuple[float, float] | range | int


class BaseValidator:
    """校验 mixin 基类。"""

    name: str
    allowed_values: t.Any

    def validate(self, value: t.Any) -> str | None:
        raise NotImplementedError


class DiscreteValidator(BaseValidator):
    def validate(self, value: t.Any) -> str | None:
        if value not in self.allowed_values:
            return f"指标 {self.name} 返回 {value!r}，期望 {self.allowed_values} 之一"
        return None


class NumericValidator(BaseValidator):
    def validate(self, value: t.Any) -> str | None:
        if not isinstance(value, (int, float)):
            return f"指标 {self.name} 返回 {value!r}，期望数值"
        if isinstance(self.allowed_values, tuple):
            lo, hi = self.allowed_values
            if not (lo <= value <= hi):
                return f"指标 {self.name} 返回 {value}，期望区间 {self.allowed_values}"
        elif value not in self.allowed_values:
            return f"指标 {self.name} 返回 {value}，期望区间 {self.allowed_values}"
        return None


class RankingValidator(BaseValidator):
    def validate(self, value: t.Any) -> str | None:
        if not isinstance(value, list):
            return f"指标 {self.name} 返回 {value!r}，期望列表"
        if len(value) != self.allowed_values:
            return f"指标 {self.name} 返回长度 {len(value)} 的列表，期望 {self.allowed_values} 项"
        return None


def get_validator_for_allowed_values(
    allowed_values: AllowedValuesType,
) -> type[BaseValidator]:
    if isinstance(allowed_values, list):
        return DiscreteValidator
    if isinstance(allowed_values, (tuple, range)):
        return NumericValidator
    if isinstance(allowed_values, int):
        return RankingValidator
    return DiscreteValidator
