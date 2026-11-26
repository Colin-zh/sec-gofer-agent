"""数据集 I/O：CSV / JSONL 的读写（**列表列用分隔符**，与 deepeval 同经验）。

写出去时**默认不存跑出来的输出**（`include_responses=False` 的默认在 `to_jsonl` 里给反了，
见各函数说明）——黄金集进版本控制，产物不进，否则每次跑都脏 diff。

`trace` **不落盘**（`Span` 是运行时对象；要存请另行序列化）。

设计文档：docs/notes/SecGoferAgent/evaluation/开发排期.md（§一 D3/D5）
"""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from sec.evaluation.sample import ConversationalTestCase, EvaluationDataset, LLMTestCase

__all__ = [
    "TOOL_CALL_COLUMNS",
    "coerce_tool_calls",
    "DEFAULT_DELIMITER",
    "dataset_to_rows",
    "read_csv",
    "read_jsonl",
    "write_csv",
    "write_jsonl",
]

DEFAULT_DELIMITER = "|"
"""CSV / JSONL 里列表列的分隔符（`"a|b|c"` → `("a","b","c")`）。"""

_SKIP_KEYS = frozenset({"trace"})
"""不落盘的字段（运行时对象）。"""


def dataset_to_rows(
    dataset: EvaluationDataset,
    *,
    include_responses: bool = True,
    delimiter: str = DEFAULT_DELIMITER,
) -> list[dict[str, Any]]:
    """把数据集摊平成「列字典」行（供 CSV / JSONL）。

    `include_responses=False` 时**去掉跑出来的产物**（`response` / `retrieved_contexts`），
    只留输入与期望——黄金集的标准形态。
    """
    rows: list[dict[str, Any]] = []
    for sample in dataset.samples:
        row = _sample_to_row(sample, delimiter=delimiter)
        if not include_responses:
            row.pop("response", None)
            row.pop("retrieved_contexts", None)
        rows.append(row)
    return rows


def write_jsonl(
    dataset: EvaluationDataset,
    path: str | Path,
    *,
    include_responses: bool = True,
    delimiter: str = DEFAULT_DELIMITER,
) -> Path:
    """写 JSONL（一行一条样本）。返回写入路径。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    rows = dataset_to_rows(dataset, include_responses=include_responses, delimiter=delimiter)
    with target.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return target


def write_csv(
    dataset: EvaluationDataset,
    path: str | Path,
    *,
    include_responses: bool = True,
    delimiter: str = DEFAULT_DELIMITER,
) -> Path:
    """写 CSV（列表列用 `delimiter` 连接）。返回写入路径。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    rows = dataset_to_rows(dataset, include_responses=include_responses, delimiter=delimiter)
    fieldnames = sorted({key for row in rows for key in row})
    with target.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fieldnames})
    return target


def read_jsonl(path: str | Path) -> Iterator[dict[str, Any]]:
    """逐行读 JSONL（不解析列表分隔符——JSON 里本来就是列表）。"""
    with Path(path).open(encoding="utf-8") as fh:
        for line in fh:
            text = line.strip()
            if text:
                yield json.loads(text)


def read_csv(path: str | Path) -> Iterator[dict[str, Any]]:
    """读 CSV（未做类型推断；列表列的切分交给 `from_rows` 的 `column_map`）。"""
    with Path(path).open(encoding="utf-8", newline="") as fh:
        yield from csv.DictReader(fh)


def split_list(value: Any, delimiter: str) -> Any:
    """`"a|b|c"` → `("a","b","c")`；非字符串原样返回。"""
    if isinstance(value, str):
        parts = [part for part in value.split(delimiter) if part != ""]
        return tuple(parts) if parts else None
    return value


# ── 内部 ────────────────────────────────────────────────────────


def _sample_to_row(
    sample: LLMTestCase | ConversationalTestCase, *, delimiter: str
) -> dict[str, Any]:
    from dataclasses import fields

    from sec.evaluation.sample import ToolCall, Turn

    row: dict[str, Any] = {}
    for field_info in fields(sample):
        name = field_info.name
        if name in _SKIP_KEYS:
            continue
        value = getattr(sample, name)
        if value is None:
            continue
        if name == "tools_called" or name == "reference_tool_calls":
            row[name] = [_tool_to_dict(tool) for tool in value]
        elif name == "turns":
            row[name] = [_turn_to_dict(turn) for turn in value]
        elif isinstance(value, tuple):
            row[name] = (
                [_context_to_dict(item) for item in value]
                if _has_structured_contexts(value)
                else delimiter.join(str(item) for item in value)
            )
        elif isinstance(value, bool):
            row[name] = value
        elif isinstance(value, int | float | str | dict | list):
            row[name] = value
        else:
            row[name] = str(value)
    del ToolCall, Turn  # 仅用于类型标注
    return row


def _has_structured_contexts(value: tuple[Any, ...]) -> bool:
    from sec.evaluation.sample import RetrievedContext

    return any(isinstance(item, RetrievedContext) for item in value)


def _context_to_dict(item: Any) -> Any:
    """`RetrievedContext` → dict（纯 str 原样）；JSONL 能带回来源，CSV 会退化成字符串。"""
    from sec.evaluation.sample import RetrievedContext

    if not isinstance(item, RetrievedContext):
        return item
    return {
        "context": item.context,
        "source": item.source,
        "score": item.score,
        "hit_id": item.hit_id,
        "locator": item.locator,
    }


def _tool_to_dict(tool: Any) -> dict[str, Any]:
    return {
        "name": tool.name,
        "args": tool.args,
        "type": str(tool.type),
        "output": tool.output,
    }


def _turn_to_dict(turn: Any) -> dict[str, Any]:
    return {
        "role": turn.role,
        "content": turn.content,
        "retrieval_context": list(turn.retrieval_context or ()),
        "tools_called": [_tool_to_dict(t) for t in (turn.tools_called or ())],
        "latency_ms": turn.latency_ms,
        "interrupted": turn.interrupted,
    }


BOOL_COLUMNS = frozenset({"flaky"})
"""CSV 里全是字符串——布尔列必须显式还原，否则 `"False"` 是真值（实测踩到）。"""

_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off", ""})


def coerce_bool(value: Any) -> Any:
    """`"False"` → `False`（其余原样）。"""
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in _TRUE:
            return True
        if lowered in _FALSE:
            return False
    return value


TOOL_CALL_COLUMNS = frozenset({"tools_called", "reference_tool_calls"})
"""列表里装的是 `ToolCall` 的列——JSONL 里通常是 `{"name": ..., "args": {...}}` 字典。"""


def coerce_tool_calls(value: Any) -> Any:
    """`[{"name": …, "args": {…}}]` → `(ToolCall, …)`（已经是 ToolCall 就原样）。

    没有这层，数据集里的字典会一路传到指标里，炸成
    `'dict' object has no attribute 'name'`（实测）。
    """
    from sec.evaluation.sample import ToolCall, ToolType

    if not isinstance(value, list | tuple):
        return value
    out = []
    for item in value:
        if isinstance(item, ToolCall):
            out.append(item)
        elif isinstance(item, Mapping):
            raw_type = str(item.get("type") or "function")
            out.append(
                ToolCall(
                    name=str(item.get("name") or ""),
                    args=dict(item.get("args") or {}),
                    type=ToolType.MCP if raw_type == "mcp" else ToolType.FUNCTION,
                    output=item.get("output"),
                )
            )
        else:
            out.append(item)
    return tuple(out)


def rows_from_mapping(rows: Iterable[Mapping[str, Any]], *, delimiter: str) -> list[dict[str, Any]]:
    """CSV / JSONL 行 → 可喂 `EvaluationDataset.from_rows` 的列字典。

    列表列按 `delimiter` 切分（JSONL 里若是真列表则原样保留）。
    """
    from sec.evaluation.validation import LIST_COLUMNS

    out: list[dict[str, Any]] = []
    for row in rows:
        columns: dict[str, Any] = {}
        for key, value in row.items():
            if key in BOOL_COLUMNS:
                columns[key] = coerce_bool(value)
            elif key in TOOL_CALL_COLUMNS:
                columns[key] = coerce_tool_calls(value)
            elif key in LIST_COLUMNS:
                columns[key] = split_list(value, delimiter) if isinstance(value, str) else value
            elif value != "":
                columns[key] = value
        out.append(columns)
    return out
