"""按 `Settings` 现造 `ModelProvider`（deepeval `initialize_model` 的 `model=None` 分支）。

指标/分类器的 `provider=None` 走这里，所以示例里可以写 `Faithfulness()` 空括号。
"""

from __future__ import annotations

import typing as t

from sec.llm.anthropic_provider import AnthropicProvider
from sec.llm.openai_provider import OpenAIProvider

if t.TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider

__all__ = ["resolve_provider"]


def resolve_provider(
    settings: Settings | None = None,
    *,
    on_call: t.Any = None,
) -> ModelProvider:
    """按 `settings.provider` 分派（`openai` / `anthropic`）。

    `settings=None` → `current_settings()`（`sec.configure()` 设过就用它，否则从 env 建）。
    """
    if settings is None:
        from sec.config import current_settings

        settings = current_settings()
    if settings.provider == "openai":
        return OpenAIProvider(
            api_key=settings.openai_api_key or "",
            model=settings.openai_model,
            base_url=settings.openai_base_url,
            timeout=settings.timeout,
            max_output_tokens=settings.max_output_tokens,
            max_retries=settings.max_retries,
            on_call=on_call,
        )
    if settings.provider == "anthropic":
        return AnthropicProvider(
            api_key=settings.anthropic_api_key or "",
            model=settings.anthropic_model,
            timeout=settings.timeout,
            max_output_tokens=settings.max_output_tokens,
            max_retries=settings.max_retries,
            on_call=on_call,
        )
    raise ValueError(f"unsupported provider: {settings.provider!r}")
