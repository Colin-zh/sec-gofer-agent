"""模型调用用量账本：按 kind 聚合 `ModelCallRecord`。

数据源是 provider 的 `on_call` 回调（见 `sec.llm.calls`），
主线与辅助调用统一记账，不再区分两套路径。

见 docs/notes/SecGoferAgent/observability/metering.md。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sec.llm.calls import CallKind, ModelCallRecord


@dataclass
class UsageLedger:
    """收集一次 run 内的全部模型调用，并按 kind / 前缀聚合。"""

    _items: list[ModelCallRecord] = field(default_factory=list)

    def record(self, call: ModelCallRecord) -> None:
        self._items.append(call)

    @property
    def calls(self) -> tuple[ModelCallRecord, ...]:
        """全部调用（含主对话）。"""
        return tuple(self._items)

    @property
    def aux_calls(self) -> tuple[ModelCallRecord, ...]:
        """辅助调用（排除 `chat`）。"""
        return tuple(c for c in self._items if c.kind != CallKind.CHAT)

    def summary(self) -> dict[str, dict[str, Any]]:
        """按 kind 聚合；`prefix()` 可按前缀再聚合。"""
        result: dict[str, dict[str, Any]] = {}
        for call in self._items:
            acc = result.setdefault(
                call.kind,
                {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0},
            )
            acc["calls"] += 1
            acc["input_tokens"] += call.usage.input_tokens or 0
            acc["output_tokens"] += call.usage.output_tokens or 0
            acc["cost_usd"] += call.usage.cost_usd or 0.0
        return result

    def prefix(self) -> dict[str, dict[str, Any]]:
        """按命名空间前缀聚合（`chat` / `context` / `memory` / `guardrails` …）。"""
        result: dict[str, dict[str, Any]] = {}
        for kind, acc in self.summary().items():
            prefix = kind.split(".")[0]
            target = result.setdefault(
                prefix, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
            )
            for key, value in acc.items():
                target[key] += value
        return result
