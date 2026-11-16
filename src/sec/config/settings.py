"""配置定义与加载。

定义 SDK 全局配置模型（Settings），提供从环境变量的加载与显式覆盖机制。
密钥仅从环境变量/显式传入，不落配置文件。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from dotenv import load_dotenv


def _first(overrides: dict[str, Any], key: str, env: str, default: Any) -> Any:
    """优先级：显式 overrides > 环境变量 > 默认值。"""
    if key in overrides and overrides[key] is not None:
        return overrides[key]
    value = os.environ.get(env)
    if value:
        return value
    return default


def _as_int(value: Any, default: int) -> int:
    return default if value is None else int(value)


def _as_float(value: Any, default: float) -> float:
    return default if value is None else float(value)


def _as_optional_int(value: Any) -> int | None:
    return None if value is None else int(value)


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


@dataclass(frozen=True, slots=True)
class Settings:
    """SDK 全局配置（所有可配置参数）。"""

    # 模型
    provider: str = "openai"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str | None = None
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-sonnet-4-5"
    # Embedding（独立于聊天模型）
    embedding_base_url: str | None = None
    embedding_model: str | None = None
    embedding_api_key: str | None = None
    # Jev 兼容结构化决策服务（独立于聊天模型）
    jev_base_url: str | None = None
    jev_api_key: str | None = None
    jev_model: str | None = None
    # 运行
    max_steps: int = 10
    max_output_tokens: int | None = None
    timeout: float = 60.0
    max_retries: int = 3
    # 上下文（P2）
    context_window_tokens: int = 128000
    compression_threshold: float = 0.8
    keep_recent_tokens: int = 20000
    context_compression: bool = False
    # 存储（P2）
    # None = 「没显式配置」→ SessionStore 会按「有 database_url 就用 database」推断。
    # 显式写成 "in_memory" 才能强制内存（即使配了 database_url）。
    storage_backend: str | None = None
    database_url: str | None = None
    # LLM 响应缓存（离线评估用）。None = 关：生产对话开缓存会让同一问题永远得到旧答案。
    llm_cache_dir: str | None = None
    log_level: str = "INFO"  # sec 命名空间日志级别（DEBUG/INFO/WARNING/ERROR）

    @classmethod
    def from_env(cls, **overrides: Any) -> Settings:
        """从环境变量加载，显式 overrides 优先。

        内部加载 .env（如存在），密钥仅从环境变量/显式传入读取。
        """
        load_dotenv()

        return cls(
            provider=_first(overrides, "provider", "SEC_PROVIDER", "openai"),
            openai_api_key=_first(overrides, "openai_api_key", "OPENAI_API_KEY", None),
            openai_model=_first(overrides, "openai_model", "OPENAI_MODEL", "gpt-4o-mini"),
            openai_base_url=_first(overrides, "openai_base_url", "OPENAI_BASE_URL", None),
            anthropic_api_key=_first(overrides, "anthropic_api_key", "ANTHROPIC_API_KEY", None),
            anthropic_model=_first(
                overrides,
                "anthropic_model",
                "ANTHROPIC_MODEL",
                "claude-sonnet-4-5",
            ),
            embedding_base_url=_first(overrides, "embedding_base_url", "EMBEDDING_BASE_URL", None),
            embedding_model=_first(overrides, "embedding_model", "EMBEDDING_MODEL", None),
            embedding_api_key=_first(overrides, "embedding_api_key", "EMBEDDING_API_KEY", None),
            jev_base_url=_first(overrides, "jev_base_url", "JEV_BASE_URL", None),
            jev_api_key=_first(overrides, "jev_api_key", "JEV_API_KEY", None),
            jev_model=_first(overrides, "jev_model", "JEV_MODEL", None),
            max_steps=_as_int(_first(overrides, "max_steps", "SEC_MAX_STEPS", 10), 10),
            max_output_tokens=_as_optional_int(
                _first(
                    overrides,
                    "max_output_tokens",
                    "SEC_MAX_OUTPUT_TOKENS",
                    None,
                )
            ),
            timeout=_as_float(_first(overrides, "timeout", "SEC_TIMEOUT", 60.0), 60.0),
            max_retries=_as_int(_first(overrides, "max_retries", "SEC_MAX_RETRIES", 3), 3),
            context_window_tokens=_as_int(
                _first(
                    overrides,
                    "context_window_tokens",
                    "SEC_CONTEXT_WINDOW_TOKENS",
                    128000,
                ),
                128000,
            ),
            compression_threshold=_as_float(
                _first(
                    overrides,
                    "compression_threshold",
                    "SEC_COMPRESSION_THRESHOLD",
                    0.8,
                ),
                0.8,
            ),
            keep_recent_tokens=_as_int(
                _first(
                    overrides,
                    "keep_recent_tokens",
                    "SEC_KEEP_RECENT_TOKENS",
                    20000,
                ),
                20000,
            ),
            context_compression=_as_bool(
                _first(
                    overrides,
                    "context_compression",
                    "SEC_CONTEXT_COMPRESSION",
                    False,
                )
            ),
            storage_backend=_first(overrides, "storage_backend", "SEC_STORAGE_BACKEND", None),
            database_url=_first(overrides, "database_url", "SEC_DATABASE_URL", None),
            llm_cache_dir=_first(overrides, "llm_cache_dir", "SEC_LLM_CACHE_DIR", None),
            log_level=_first(overrides, "log_level", "SEC_LOG_LEVEL", "INFO"),
        )
