"""敏感字段脱敏：密钥 / PII（logging 与 guardrails 共用，单一正则来源）。

- `SECRET_RE` / `redact_secrets`：密钥键值对（api_key=xxx）
- `PII_RE` / `redact_pii`：手机号 / 邮箱 / 身份证
- `redact`：日志用（两者叠加）
"""

from __future__ import annotations

import re
from typing import Any

# 密钥键值对：api_key=xxx / password: xxx / access_token=xxx
SECRET_RE = re.compile(r"(?i)\b(?:api[_-]?key|password|secret|access[_-]?token)\s*[:=]\s*\S+")

# PII：手机号（可带 +86）/ 邮箱 / 身份证
PII_RE = re.compile(
    r"(?:\+?86[- ]?)?1[3-9]\d{9}"
    r"|\b[\w.-]+@[\w.-]+\.\w+\b"
    r"|\b\d{17}[\dXx]\b"
)

_REDACTED = "[REDACTED]"

# 敏感字段名（结构化参数里的 key，如 {"api_key": "..."}）
SECRET_KEY_RE = re.compile(
    r"(?i)(api[_-]?key|apikey|password|passwd|secret|"
    r"access[_-]?token|refresh[_-]?token|authorization|credential|private[_-]?key)"
)


def _keep_key(match: re.Match[str]) -> str:
    """保留键名，只遮蔽值：api_key=sk-xxx → api_key=[REDACTED]。"""
    text = match.group(0)
    for sep in ("=", ":"):
        idx = text.find(sep)
        if idx != -1:
            return f"{text[:idx]}{sep}{_REDACTED}"
    return _REDACTED


def redact_secrets(text: str) -> str:
    """遮蔽密钥值（保留键名，便于诊断）。"""
    return SECRET_RE.sub(_keep_key, text)


def redact_pii(text: str) -> str:
    """遮蔽 PII（手机号/邮箱/身份证）。"""
    return PII_RE.sub(_REDACTED, text)


def redact(text: str) -> str:
    """通用脱敏（密钥 + PII 叠加），供日志/事件 sink 使用。"""
    return redact_pii(redact_secrets(text))


def redact_mapping(data: Any) -> Any:
    """递归处理 dict / list：**按字段名**整体遮蔽敏感值。

    用于结构化数据（工具入参、span attrs）——此时密钥是 value，
    文本级 `SECRET_RE`（匹配 `api_key=xxx`）识别不到。
    """
    if isinstance(data, dict):
        result: dict[Any, Any] = {}
        for key, value in data.items():
            if isinstance(key, str) and SECRET_KEY_RE.search(key):
                result[key] = _REDACTED
            else:
                result[key] = redact_mapping(value)
        return result
    if isinstance(data, (list, tuple)):
        return [redact_mapping(item) for item in data]
    if isinstance(data, str):
        return redact(data)
    return data
