"""LLM 响应缓存：同一输入不重复花钱，且保证「同输入 → 同输出」。

**为什么评估需要它**：

一次评估 = `样本数 × LLM 指标数` 次调用。改一个指标的 prompt 重跑时，**其余指标的
输入一个字节都没变**——没有缓存就把同样的问题重新问了一遍模型：

| 50 样本 × 8 指标，只改 1 个指标的 prompt | 调用次数 |
| --- | --- |
| 无缓存 | 600 |
| 有缓存 | 50 |

比省钱更重要的是**可复现性**：温度 > 0 时同一个 prompt 两次打分可能差 ±0.05，
`ReportDiff` 里的变化就分不清「改动有效」还是「模型抖动」。缓存让**没变的部分
逐位相同**，剩下的差异才是真实信号——这是 RSI 归因成立的前提。

**key 必须含全部 messages**：否则改了 prompt 还命中旧缓存，分数纹丝不动，
你会误判「这个改动无效」（假阴性，比多花钱危险得多）。

**只在离线场景开**（评估 / 校准 / 合成）。生产对话不要开——用户问同一句话
应该得到新答案，不是上一次的旧答案。

设计文档：docs/notes/SecGoferAgent/ragas借鉴规划.md（⑤）
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import tempfile
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast

from sec.messages.message import (
    AssistantMessage,
    message_from_dict,
    message_to_dict,
)

if TYPE_CHECKING:
    from sec.config.settings import Settings
    from sec.llm.base import ModelProvider, ModelRequestOptions, StreamEvent
    from sec.messages.message import AnyMessage
    from sec.tools.tool import ToolSpec

CACHE_HIT_FLAG = "sec.cache_hit"
"""命中标记写进 `metadata`：计量层据此判断「这次没有真实调用」。"""

__all__ = [
    "CacheBackend",
    "CachedProvider",
    "DiskCacheBackend",
    "CACHE_HIT_FLAG",
    "InMemoryCacheBackend",
    "cache_key",
    "with_cache",
]

_KEY_VERSION = "v1"
"""key 格式版本：改序列化方式或 key 组成时递增，自动让旧缓存失效。"""


class CacheBackend(Protocol):
    """缓存后端：只要求「按字符串 key 存取 JSON 兼容值」。"""

    def get(self, key: str) -> dict[str, Any] | None: ...

    def set(self, key: str, value: dict[str, Any]) -> None: ...

    def has(self, key: str) -> bool: ...


class InMemoryCacheBackend:
    """进程内缓存（测试 / 单次评估）。"""

    def __init__(self) -> None:
        self._data: dict[str, dict[str, Any]] = {}
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> dict[str, Any] | None:
        return self._data.get(key)

    def set(self, key: str, value: dict[str, Any]) -> None:
        self._data[key] = value

    def has(self, key: str) -> bool:
        return key in self._data

    def __len__(self) -> int:
        return len(self._data)


class DiskCacheBackend:
    """落盘缓存：`<root>/<sha 前 2 位>/<sha>.json`。

    分两级目录，避免单目录几十万文件。写入用「临时文件 + `os.replace`」，
    进程被杀也不会留下半个 JSON（半个 JSON 会让下一次读取抛解析错误）。
    """

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = Path(root)
        self.hits = 0
        self.misses = 0

    def _path(self, key: str) -> Path:
        return self.root / key[:2] / f"{key}.json"

    def get(self, key: str) -> dict[str, Any] | None:
        path = self._path(key)
        try:
            with path.open(encoding="utf-8") as fh:
                return json.load(fh)
        except FileNotFoundError:
            return None

    def has(self, key: str) -> bool:
        return self._path(key).is_file()

    def set(self, key: str, value: dict[str, Any]) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(value, fh, ensure_ascii=False)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def __len__(self) -> int:
        return sum(1 for _ in self.root.glob("*/*.json")) if self.root.is_dir() else 0


def cache_key(
    messages: Sequence[AnyMessage],
    tools: Sequence[ToolSpec] = (),
    options: ModelRequestOptions | None = None,
    *,
    model: str = "",
) -> str:
    """`sha256(版本 + 模型 + messages + tools + options)`。

    用 `message_to_dict`（storage 层同一套序列化）而不是 `repr`：
    `repr` 含 `timestamp` / 内存地址，会让永远不该命中的东西假装不同、
    也会让本该命中的东西假装不同。
    """
    payload = {
        "v": _KEY_VERSION,
        "model": model,
        # timestamp / metadata 不参与语义，剥掉才能命中
        "messages": [_semantic(message_to_dict(m)) for m in messages],
        "tools": [_semantic(_as_dict(t)) for t in tools],
        "options": _semantic(_as_dict(options)),
    }
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=repr)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class CachedProvider:
    """把任意 `ModelProvider` 包一层缓存（组合，不侵入 provider 实现）。

    ```python
    provider = CachedProvider(OpenAIProvider(settings), DiskCacheBackend(".cache/llm"))
    ```

    **只缓存 `complete()`**：`stream()` 是增量输出，缓存它等于放弃流式语义。
    provider 内部若用 `complete_from_stream` 实现 `complete()`，本类包在
    `complete()` 这一层，仍然有效。

    命中**不产生 `ModelCallRecord`**（没有真实调用、没有 token 消耗）；
    命中率看 `stats`。
    """

    def __init__(
        self,
        inner: ModelProvider,
        backend: CacheBackend,
        *,
        model: str | None = None,
    ) -> None:
        self.inner = inner
        self.backend = backend
        # provider 不一定暴露 model；退化到类名，只影响 key 的区分度
        self.model = model or str(getattr(inner, "model", "") or type(inner).__name__)
        self.hits = 0
        self.misses = 0

    async def complete(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolSpec] = (),
        options: ModelRequestOptions | None = None,
        *,
        on_call: Any = None,
    ) -> AssistantMessage:
        key = cache_key(messages, tools, options, model=self.model)
        cached = self.backend.get(key)
        if cached is not None:
            self.hits += 1
            hit = cast("AssistantMessage", message_from_dict(cached))
            # 命中**没有真实调用**，也就没有 token 消耗。不清零的话
            # 调用方的计量（`total_tokens` / `cache_read_tokens`）会把上次的用量重复算一遍。
            return dataclasses.replace(
                hit,
                usage=None,
                metadata={**dict(hit.metadata), CACHE_HIT_FLAG: "1"},
            )
        self.misses += 1
        message = await self.inner.complete(messages, tools, options, on_call=on_call)
        self.backend.set(key, message_to_dict(message))
        return message

    def stream(
        self,
        messages: Sequence[AnyMessage],
        tools: Sequence[ToolSpec] = (),
        options: ModelRequestOptions | None = None,
        *,
        on_call: Any = None,
    ) -> AsyncIterator[StreamEvent]:
        """流式不缓存（增量语义无法回放），直接转发。"""
        return self.inner.stream(messages, tools, options, on_call=on_call)

    async def aclose(self) -> None:
        await self.inner.aclose()

    @property
    def stats(self) -> dict[str, float]:
        total = self.hits + self.misses
        return {
            "hits": self.hits,
            "misses": self.misses,
            "total": total,
            "hit_rate": round(self.hits / total, 3) if total else 0.0,
        }

    def __repr__(self) -> str:
        return f"CachedProvider(model={self.model!r}, backend={type(self.backend).__name__})"


def with_cache(provider: ModelProvider, settings: Settings | None) -> ModelProvider:
    """按 `Settings.llm_cache_dir` 决定是否包缓存（没配就原样返回）。

    默认**关**：生产对话开缓存会让同一问题永远得到旧答案。
    """
    root = getattr(settings, "llm_cache_dir", None) if settings is not None else None
    if not root:
        return provider
    return CachedProvider(provider, DiskCacheBackend(root))


def _as_dict(value: Any) -> Any:
    if value is None:
        return None
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    return value


def _semantic(data: Any) -> Any:
    """剥掉不参与语义的字段（时间戳 / 元数据），让 key 稳定。"""
    if isinstance(data, dict):
        return {k: _semantic(v) for k, v in data.items() if k not in _NOISE_KEYS}
    if isinstance(data, list):
        return [_semantic(v) for v in data]
    return data


_NOISE_KEYS = frozenset({"timestamp", "metadata", "latency_ms", "attempts"})
