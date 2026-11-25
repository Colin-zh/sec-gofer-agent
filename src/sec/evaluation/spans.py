"""Span 树工具：展平 / 按 kind 筛 / 渲染。

轨迹指标（`StepEfficiency` / `EndlessLoopDetection` / `TaskPermission` …）都要遍历
`LLMTestCase.trace`，所以把常用遍历收在这里，避免每个指标各写一遍递归。

设计文档：docs/notes/SecGoferAgent/evaluation/开发排期.md（§一 E）
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from sec.observability.tracing import Span

__all__ = [
    "llm_spans",
    "render_spans",
    "trace_json",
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


def trace_json(trace: Span | None, *, indent: int = 2) -> str:
    """把 span 树渲染成 **JSON**（`trace` 类指标的提示词用它，不用 `render_spans`）。

    为什么必须用 JSON：上游的提示词示例就是嵌套 JSON

    ```json
    {"name": "trip_planner", "type": "agent", "input": {"input": "..."}, "children": [...]}
    ```

    示例教模型「去根节点的 `input` 里找用户请求」「`children` 里是子 span」。
    如果实际喂进去的是 `render_spans()` 那种缩进文本，模型得自己跨越格式差异去猜，
    抽取质量会掉——实测过：示例是 JSON、输入是文本时，模型会把 `input=…` 那行当噪声。

    结构与 deepeval `serialize_to_json` 对齐：`name` / `type` / `input` / `output` /
    `children`，外加 `duration_ms` / `status`。`Span.kind` → `type`，
    `attrs` 里的键（`input` / `output` / `reasoning` / `prompt` …）提到顶层。

    **键名就是 sec 自己的**（不做归一）：根节点 `input` / `output`、
    工具 `args` / `result`、LLM `input` / `output` / `reasoning`。
    提示词按这套键名写——不要为了「看起来像上游示例」再造一套 `input` / `output` 别名，
    两套键最终一定会漂。
    """
    if trace is None:
        return "null"

    def node(span: Span) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": span.name,
            "type": span.kind,
            "duration_ms": round(span.duration_ms, 1),
            "status": span.status,
        }
        payload.update(span.attrs)
        payload["children"] = [node(child) for child in span.children]
        return payload

    return json.dumps(node(trace), ensure_ascii=False, indent=indent, default=str)
