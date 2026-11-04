"""ID 生成：业务实体用 UUIDv7（时间有序），trace 用 UUIDv4（随机）。

见 docs/notes/SecGoferAgent/utils/id.md。
"""

from __future__ import annotations

import uuid

from uuid_utils import uuid7


def new_id() -> str:
    """业务实体 ID：UUIDv7（时间有序），32 hex。

    用于 session / session entry / 向量记录等「按时间追加、会排序」的实体。
    """
    return uuid7().hex


def new_trace_id() -> str:
    """trace ID：UUIDv4（随机），32 hex，W3C trace_id 兼容。

    trace 不参与排序、不做主键；随机性更安全（不可预测）。
    """
    return uuid.uuid4().hex


def new_span_id() -> str:
    """span ID：UUIDv4 截 16 hex（64 bit 全随机），符合 OTel span_id 规范。

    不用 v7 截断：v7[:16] 只剩 12 bit 随机（同毫秒仅 4096 个），
    span 排序由 start_time 保证，不需要 ID 时间序。
    """
    return uuid.uuid4().hex[:16]
