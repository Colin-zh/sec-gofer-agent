"""Embedding 模型接口。

定义文本向量化（Embedder）协议与 OpenAI 兼容实现，
与 chat 模型（base.py 的 complete/stream）协议独立。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from openai import APIConnectionError, APIStatusError, AsyncOpenAI

from sec.config.settings import Settings
from sec.exceptions.errors import EmbedderError

type Embedding = tuple[float, ...]


class Embedder(Protocol):
    """文本向量化协议。"""

    async def embed(self, texts: Sequence[str]) -> list[Embedding]: ...

    async def aclose(self) -> None: ...


class OpenAICompatibleEmbedder:
    """OpenAI 兼容 /embeddings 端点实现（覆盖 Ollama / vLLM / 本地服务）。"""

    @classmethod
    def from_settings(cls, settings: Settings) -> OpenAICompatibleEmbedder:
        """使用统一配置；仅在构造 embedding 客户端时要求端点和模型。"""
        if not settings.embedding_base_url or not settings.embedding_base_url.strip():
            raise ValueError("EMBEDDING_BASE_URL is required to configure an embedder")
        if not settings.embedding_model or not settings.embedding_model.strip():
            raise ValueError("EMBEDDING_MODEL is required to configure an embedder")
        return cls(
            base_url=settings.embedding_base_url,
            model=settings.embedding_model,
            api_key=settings.embedding_api_key,
            timeout=settings.timeout,
        )

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str | None = None,
        timeout: float = 60.0,
        max_input_tokens: int = 512,
    ) -> None:
        self._model = model
        self.max_input_tokens = max_input_tokens
        self._client = AsyncOpenAI(
            base_url=base_url,
            api_key=api_key or "not-needed",  # 部分自托管服务不校验 key
            timeout=timeout,
            max_retries=0,
        )

    async def embed(self, texts: Sequence[str]) -> list[Embedding]:
        """返回与输入顺序对应的向量；失败抛 EmbedderError。"""
        if not texts:
            return []
        try:
            response = await self._client.embeddings.create(
                model=self._model,
                input=list(texts),
            )
        except (APIConnectionError, APIStatusError) as exc:
            raise EmbedderError("embedding request failed") from exc

        data = getattr(response, "data", None)
        if not data:
            raise EmbedderError("embedding response contained no data")

        vectors: list[Embedding] = []
        for item in data:
            vector = getattr(item, "embedding", None)
            if not isinstance(vector, (list, tuple)):
                raise EmbedderError("embedding item missing a vector")
            vectors.append(tuple(float(x) for x in vector))

        if len(vectors) != len(texts):
            raise EmbedderError("embedding result count does not match input")
        return vectors

    async def aclose(self) -> None:
        """关闭底层客户端。"""
        await self._client.close()
