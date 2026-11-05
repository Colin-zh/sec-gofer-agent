"""结构化日志：JSON 格式 + contextvars 上下文注入 + 敏感字段脱敏。

横切关注点，供各模块通过 `get_logger(name)` 获取带上下文的 logger。
上下文用 contextvars 协程安全注入（session_id / trace_id 等 run 级字段）。
"""

from __future__ import annotations

import contextvars
import json
import logging
from typing import Any

from sec.utils.redact import redact

_CTX: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "sec_log_ctx", default=None
)


def bind(**fields: Any) -> None:
    """注入结构化上下文字段（如 session_id=..., trace_id=...），协程安全。"""
    _CTX.set({**(_CTX.get() or {}), **fields})


def unbind() -> None:
    """清空上下文字段。"""
    _CTX.set(None)


class JsonFormatter(logging.Formatter):
    """结构化 JSON 输出：时间 / 级别 / logger / 消息 / 上下文字段 / 事件字段 / 异常。"""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
        }
        payload.update(_CTX.get() or {})
        payload.update(getattr(record, "sec_fields", None) or {})  # 事件 sink 的结构化字段
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


class RedactFilter(logging.Filter):
    """脱敏过滤器：在 formatter 前遮蔽敏感字段（双保险）。"""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = ()
        return True


def get_logger(name: str) -> logging.Logger:
    """返回带结构化输出 + 脱敏的 logger（幂等，不重复加 handler）。"""
    logger = logging.getLogger(f"sec.{name}")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.addFilter(RedactFilter())
        logger.setLevel(logging.NOTSET)  # 继承父级 sec.* 的级别
        logger.propagate = False
        # 保证 sec 命名空间有默认级别：不依赖调用方是否调过 configure()
        # （直接用 EventBus/run_loop、不经 runner.run 的路径也能输出 INFO）
        sec_logger = logging.getLogger("sec")
        if sec_logger.level == logging.NOTSET:
            sec_logger.setLevel(logging.INFO)
    return logger


def configure(level: int = logging.INFO) -> None:
    """设置 sec 命名空间的日志级别（默认 INFO）。"""
    logging.getLogger("sec").setLevel(level)
