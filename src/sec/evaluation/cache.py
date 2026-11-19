"""指标**结果级**缓存：跳过整条指标链，而不只是 LLM 那一跳。

与 `llm/cache.py`（调用级）的分工：

| 层级 | key | 省掉 |
| --- | --- | --- |
| `llm/cache.py` | model + messages + tools + options | 一次模型调用 |
| **本模块** | 指标配置 + 样本列 + prompt 哈希 | **整个指标链**（抽取 + 判定 + 解析） |

key 里**必须含指标配置与 prompt 文本**——否则改了 prompt 还命中旧结果，
分数纹丝不动，你会误判「这个改动无效」（与 `llm/cache.py` 同一个教训）。

**默认关**：与 `llm/cache.py` 一致，生产别开（会拿到旧答案）。

设计文档：docs/notes/SecGoferAgent/evaluation/开发排期.md（§一 ⑧ / K2）
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from sec.llm.cache import DiskCacheBackend, InMemoryCacheBackend

if TYPE_CHECKING:
    from sec.evaluation.metrics.base import Metric
    from sec.evaluation.metrics.result import MetricResult
    from sec.evaluation.sample import ConversationalTestCase, LLMTestCase
    from sec.llm.cache import CacheBackend

__all__ = ["CacheConfig", "ResultCache", "metric_config_key"]

_CONFIG_KEYS = (
    "name",
    "threshold",
    "lower_is_better",
    "sample_type",
    "requires_trace",
    "strict_mode",
    "mode",
    "reduction",
    "beta",
    "weights",
    "coeff",
    "criteria",
    "steps",
)
"""参与 key 的指标配置字段（存在才取）。"""


@dataclass(frozen=True, slots=True)
class CacheConfig:
    """结果级缓存开关（与 deepeval `CacheConfig` 同名同义）。"""

    write_cache: bool = True
    use_cache: bool = False


def metric_config_key(
    metric: Metric,
    sample: LLMTestCase | ConversationalTestCase,
    columns: Mapping[str, Any],
) -> str:
    """`sha256(指标类名 + 配置 + prompt 哈希 + 样本列)`。

    `columns` 是该指标实际会读的列（`required_columns()` 挑出来的），
    这样「同一指标 + 同一输入」必然命中、「配置或 prompt 变了」必然 miss。
    """
    prompts: dict[str, str] = {}
    raw_provider: Any = getattr(metric, "prompt_instructions", None)
    if callable(raw_provider):
        try:
            value = raw_provider()
        except Exception:  # noqa: BLE001 — 拿不到 prompt 就不进 key
            value = None
        if isinstance(value, dict):
            prompts = {str(key): str(item) for key, item in value.items()}

    config = {key: _jsonable(getattr(metric, key)) for key in _CONFIG_KEYS if hasattr(metric, key)}
    payload = {
        "metric": type(metric).__name__,
        "config": config,
        "prompts": prompts,
        "columns": {key: _jsonable(value) for key, value in columns.items()},
    }
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=repr)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class ResultCache:
    """把 `MetricResult` 存成 JSON 再读回来（磁盘或内存）。"""

    def __init__(self, backend: CacheBackend, *, config: CacheConfig | None = None) -> None:
        self.backend = backend
        self.config = config or CacheConfig()

    @classmethod
    def disk(cls, root: str, *, config: CacheConfig | None = None) -> ResultCache:
        return cls(DiskCacheBackend(root), config=config)

    @classmethod
    def memory(cls, *, config: CacheConfig | None = None) -> ResultCache:
        return cls(InMemoryCacheBackend(), config=config)

    def get(self, key: str) -> MetricResult | None:
        if not self.config.use_cache:
            return None
        stored = self.backend.get(key)
        if stored is None:
            return None
        from sec.evaluation.metrics.result import Diagnosis, MetricResult

        diagnosis_payload = stored.get("diagnosis")
        diagnosis = (
            Diagnosis(
                category=diagnosis_payload.get("category", ""),
                evidence=tuple(diagnosis_payload.get("evidence", ())),
                suggestion=diagnosis_payload.get("suggestion", ""),
            )
            if diagnosis_payload
            else None
        )
        return MetricResult(
            metric=stored["metric"],
            value=float(stored["value"]),
            reason=stored.get("reason", ""),
            traces=dict(stored.get("traces", {})),
            status=stored.get("status", "scored"),
            diagnosis=diagnosis,
            threshold=float(stored.get("threshold", 0.5)),
            lower_is_better=bool(stored.get("lower_is_better", False)),
            threshold_explicit=bool(stored.get("threshold_explicit", False)),
        )

    def set(self, key: str, result: MetricResult) -> None:
        if not self.config.write_cache:
            return
        payload = {
            "metric": result.metric,
            "value": result.value,
            "reason": result.reason,
            "traces": _jsonable(result.traces),
            "status": result.status,
            "threshold": result.threshold,
            "lower_is_better": result.lower_is_better,
            "threshold_explicit": result.threshold_explicit,
            "diagnosis": (
                dataclasses.asdict(result.diagnosis) if result.diagnosis is not None else None
            ),
        }
        self.backend.set(key, payload)

    @property
    def stats(self) -> dict[str, Any]:
        return {
            "use_cache": self.config.use_cache,
            "write_cache": self.config.write_cache,
            "backend": type(self.backend).__name__,
        }


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [_jsonable(item) for item in value]
    return repr(value)
