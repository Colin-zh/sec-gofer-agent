"""Span 树工具：展平 / 按 kind 筛 / 渲染。

轨迹指标（`StepEfficiency` / `AgentLoopDetection` / `TaskPermission` …）都要遍历
`LLMTestCase.trace`，所以把常用遍历收在这里，避免每个指标各写一遍递归。

设计文档：docs/notes/SecGoferAgent/evaluation/开发排期.md（§一 E）
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sec.observability.tracing import Span

__all__ = [
    "llm_spans",
    "render_spans",
    "spans_of",
    "spans_of_kind",
    "tool_spans",
]


def spans_of(trace: Span | None) -> tuple[Span, ...]:
    """先序展平整棵 span 树（含根）。`trace=None` 返回空元组。"""
    if trace is None:
        return ()
    out: list[Span] = []

    def walk(node: Span) -> None:
        out.append(node)
        for child in node.children:
            walk(child)

    walk(trace)
    return tuple(out)


def spans_of_kind(trace: Span | None, kind: str) -> tuple[Span, ...]:
    """按 `kind` 筛（`run` / `turn` / `llm` / `tool` / `retrieve` / `custom` / …）。"""
    return tuple(s for s in spans_of(trace) if s.kind == kind)


def tool_spans(trace: Span | None) -> tuple[Span, ...]:
    """所有工具 span（`ToolPermission` / `ToolUse` / 打转检测用）。"""
    return spans_of_kind(trace, "tool")


def llm_spans(trace: Span | None) -> tuple[Span, ...]:
    """所有模型调用 span（`StepEfficiency` 数步数用）。"""
    return spans_of_kind(trace, "llm")


def render_spans(trace: Span | None, *, max_attrs: int = 3) -> str:
    """把 span 树渲染成缩进文本（调试 / 报告附注）。

    ```text
    run                    1932ms  ok
    ├─ turn                 420ms  ok
    │  ├─ llm               310ms  ok   kind=chat
    │  └─ tool               81ms  ok   name=lookup_order  args={order_id:A1}
    └─ turn                 290ms  ok
    ```
    """
    if trace is None:
        return "(no trace)"

    lines: list[str] = []

    def walk(node: Span, prefix: str, is_last: bool) -> None:
        branch = "" if prefix == "" else ("└─ " if is_last else "├─ ")
        head = f"{prefix}{branch}{node.name}"
        detail = f"{node.duration_ms:>7.0f}ms  {node.status}"
        suffix = _attrs_suffix(node, max_attrs)
        lines.append(f"{head:<40} {detail}{suffix}")
        child_prefix = prefix if prefix == "" else prefix
        inner = "" if prefix == "" else child_prefix
        next_prefix = inner + ("   " if is_last or prefix == "" else "│  ")
        for index, child in enumerate(node.children):
            walk(child, next_prefix, index == len(node.children) - 1)

    walk(trace, "", True)
    return "\n".join(lines)


def _attrs_suffix(node: Span, limit: int) -> str:
    if not node.attrs:
        return ""
    parts: list[str] = []
    for key in list(node.attrs)[:limit]:
        value = node.attrs[key]
        text = str(value)
        if len(text) > 48:
            text = text[:48] + "…"
        parts.append(f"{key}={text}")
    return "   " + "  ".join(parts)
