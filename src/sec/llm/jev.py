"""Jev 兼容的结构化决策服务客户端，独立于聊天与向量模型接口。"""

from __future__ import annotations

from typing import Any

import httpx

from sec.config.settings import Settings
from sec.exceptions.errors import JevError


class JevClient:
    """调用 Jev 或兼容服务的 /v1/systemone，返回原始响应。"""

    @classmethod
    def from_settings(cls, settings: Settings) -> JevClient:
        if not settings.jev_base_url or not settings.jev_base_url.strip():
            raise ValueError("JEV_BASE_URL is required to configure a Jev client")
        return cls(
            base_url=settings.jev_base_url,
            api_key=settings.jev_api_key,
            model=settings.jev_model,
            timeout=settings.timeout,
        )

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        base_url = base_url.strip()
        url = httpx.URL(base_url)
        if url.scheme not in ("http", "https") or not url.host or url.query or url.fragment:
            raise ValueError("base_url must be an absolute HTTP(S) URL without query or fragment")
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else None
        self._model = model
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers=headers,
            timeout=timeout,
        )

    async def predict(
        self,
        *,
        state: str | dict[str, Any] | list[Any],
        questions: dict[str, dict[str, Any]],
        model: str | None = None,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """提交状态与问题，返回服务端完整 JSON；options 可传其他请求字段。"""
        payload = dict(options or {})
        if {"state", "questions", "model"} & payload.keys():
            raise ValueError("options must not override state, questions or model")
        payload.update(state=state, questions=questions)
        selected_model = model if model is not None else self._model
        if selected_model is not None:
            payload["model"] = selected_model

        try:
            response = await self._client.post("v1/systemone", json=payload)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise JevError(f"Jev request failed with HTTP {exc.response.status_code}") from exc
        except httpx.RequestError as exc:
            raise JevError("Jev request failed") from exc

        try:
            result = response.json()
        except ValueError as exc:
            raise JevError("Jev response is not valid JSON") from exc
        if not isinstance(result, dict) or not isinstance(result.get("answers"), dict):
            raise JevError("Jev response is missing an answers object")
        return result

    async def aclose(self) -> None:
        """关闭底层 HTTP 客户端。"""
        await self._client.aclose()
