"""prompt 通用工具（供 prompt 包与各消费方共用）。"""

from __future__ import annotations

import json
import re

__all__ = ["clip", "parse_json"]


def parse_json(text: str) -> dict | None:
    """容错解析 LLM 输出：抓取第一个 `{...}` 块（模型常在 JSON 外面加解释）。"""
    match = re.search(r"\{.*\}", text, re.S)
    if match is None:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def clip(text: str, limit: int = 4000) -> str:
    """截断长文本（防撑爆 LLM 上下文）。"""
    return text if len(text) <= limit else text[:limit] + "\n…（截断）"
