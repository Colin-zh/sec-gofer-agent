"""dataclass → JSON Schema（轻量，覆盖 sec 用到的类型）。

sec 核心无 pydantic，用 dataclass 声明输出模型；这里生成 JSON Schema 供：
1. `SchemaPrompt.to_string` 把 schema 嵌入提示词；
2. `validate_dict` 用 `jsonschema` 校验解析出的 dict。

设计文档：docs/notes/SecGoferAgent/prompt/提示词总览.md
"""

from __future__ import annotations

import dataclasses
import types
import typing as t
from typing import get_args, get_origin, get_type_hints

from jsonschema import validate

__all__ = ["from_dict", "schema_of", "to_dict", "validate_dict"]


def schema_of(cls: type) -> dict:
    """把 dataclass 转成 JSON Schema dict。"""
    return _object_schema(cls, _seen=set())


def to_dict(instance: t.Any) -> dict:
    """dataclass 实例 → dict（递归，含嵌套 dataclass / list / dict）。"""
    return dataclasses.asdict(instance)


def validate_dict(cls: type, data: t.Any) -> None:
    """按 dataclass 的 JSON Schema 校验 dict；不合规抛 `jsonschema.ValidationError`。"""
    validate(instance=data, schema=schema_of(cls))


def from_dict(cls: type, data: t.Any) -> t.Any:
    """校验并构造 dataclass 实例（嵌套 dataclass 递归构造）。"""
    validate_dict(cls, data)
    return _construct(cls, data)


# ── 内部 ──


def _object_schema(cls: t.Any, _seen: set[type]) -> dict:
    if cls in _seen:
        raise ValueError(f"递归 dataclass 不支持: {cls}")
    _seen.add(cls)
    hints = get_type_hints(cls)
    properties: dict[str, dict] = {}
    required: list[str] = []
    for f in dataclasses.fields(cls):
        typ = hints.get(f.name, f.type)
        properties[f.name] = _field_schema(typ, _seen)
        if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING:
            required.append(f.name)
    _seen.discard(cls)
    return {
        "type": "object",
        "properties": properties,
        "required": required,
    }


def _field_schema(typ: t.Any, _seen: set[type]) -> dict:
    origin = get_origin(typ)
    if origin in (list, tuple, set, frozenset):
        args = get_args(typ)
        item = _field_schema(args[0], _seen) if args else {}
        return {"type": "array", "items": item}
    if origin in (t.Union, types.UnionType):
        args = [a for a in get_args(typ) if a is not type(None)]
        if len(args) == 1:
            return _field_schema(args[0], _seen)
        return {"anyOf": [_field_schema(a, _seen) for a in args]}
    if typ is str:
        return {"type": "string"}
    if typ is int:
        return {"type": "integer"}
    if typ is float:
        return {"type": "number"}
    if typ is bool:
        return {"type": "boolean"}
    if dataclasses.is_dataclass(typ):
        return _object_schema(typ, _seen)
    if typ is dict:
        return {"type": "object"}
    # `Literal[...]` → 枚举（**必须有 enum**）：不写的话 schema 只能表达
    # "type": "string"，模型可以自由编值（实测：`source` 返回了非 user/assistant
    # 的值 → 严格解析器直接报错 → 整轮记忆整理挂掉）。
    if origin is t.Literal:
        values = list(get_args(typ))
        if all(isinstance(v, str) for v in values):
            return {"type": "string", "enum": values}
        return {"enum": values}
    # 兜底当字符串
    return {"type": "string"}


def _construct(cls: t.Any, data: t.Any) -> t.Any:
    if dataclasses.is_dataclass(cls):
        hints = get_type_hints(cls)
        kwargs: dict[str, t.Any] = {}
        for f in dataclasses.fields(cls):
            if f.name in data:
                kwargs[f.name] = _construct(hints.get(f.name, f.type), data[f.name])
        return t.cast(type, cls)(**kwargs)
    origin = get_origin(cls)
    if origin in (list, tuple, set, frozenset):
        args = get_args(cls)
        item_type = args[0] if args else t.Any
        return [_construct(item_type, x) for x in data]
    return data
