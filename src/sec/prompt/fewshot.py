"""动态 few-shot 检索：按「当前输入」挑最相似的已标注示例注入提示词。

ragas `prompt/dynamic_few_shot.py` 的等价物，但只依赖 sec 的 `Embedder` 协议。

**为什么需要**：静态 `examples` 只能写死几个，和当前输入不一定像。
按相似度检索「和这条输入最像的已标注样本」能显著提升判定一致性——
这也是校准（`evaluation/calibration.py`）把人工标签变成 few-shot 的执行底座。

```python
store = EmbeddingExampleStore(embedder)
store.add({"user_input": "怎么退款", "response": "7 天无理由"}, {"verdict": "YES"})

class MyPrompt(SchemaPrompt[In, Out]):
    example_store = store          # ← 声明了就自动检索

await prompt.ato_string(In(...))   # 注入 ≤k 条最相似示例
```

设计文档：docs/notes/SecGoferAgent/ragas借鉴规划.md（④）
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from sec.llm.embedding import Embedder, Embedding

__all__ = [
    "EmbeddingExampleStore",
    "ExampleStore",
    "cosine",
    "default_text_of",
]

type Example = tuple[Mapping[str, Any], Mapping[str, Any]]
"""一条 few-shot 示例：`(输入列, 输出列)`，与 `SchemaPrompt.examples` 同形。"""


class ExampleStore(Protocol):
    """示例库：能存示例、能按输入找相似的。"""

    def add(self, inputs: Mapping[str, Any], output: Mapping[str, Any]) -> None: ...

    async def nearest(
        self,
        inputs: Mapping[str, Any],
        *,
        k: int = 3,
        threshold: float = 0.7,
    ) -> list[Example]: ...


def default_text_of(columns: Mapping[str, Any]) -> str:
    """把列字典压成一段用于嵌入的文本（排序保证同样输入得同样文本）。"""
    return json.dumps(dict(columns), ensure_ascii=False, sort_keys=True, default=str)


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """余弦相似度；任一向量为零向量时返回 0.0（不抛，避免一条脏数据毁一批）。"""
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class EmbeddingExampleStore:
    """用 embedding 近邻挑示例（进程内）。

    示例的向量在 `add()` 时**算一次就缓存**——评估时同一条示例会被反复检索，
    每次都重嵌入是白烧钱。
    """

    def __init__(
        self,
        embedder: Embedder,
        *,
        text_of: Any = default_text_of,
        max_examples: int = 200,
    ) -> None:
        self.embedder = embedder
        self.text_of = text_of
        self.max_examples = max_examples
        self._examples: list[Example] = []
        self._vectors: list[Embedding] = []

    @property
    def size(self) -> int:
        return len(self._examples)

    def add(self, inputs: Mapping[str, Any], output: Mapping[str, Any]) -> None:
        """同步登记（只存文本）；向量在首次 `nearest()` 时惰性算。"""
        if len(self._examples) >= self.max_examples:
            raise ValueError(
                f"示例库已满（max_examples={self.max_examples}）；"
                "注入太多示例会撑大 prompt，反而降低判定质量"
            )
        self._examples.append((dict(inputs), dict(output)))
        self._vectors.append(())

    async def nearest(
        self,
        inputs: Mapping[str, Any],
        *,
        k: int = 3,
        threshold: float = 0.7,
    ) -> list[Example]:
        """返回相似度 ≥ `threshold` 的 top-k（按相似度降序）。"""
        if not self._examples or k <= 0:
            return []
        await self._ensure_vectors()
        query, *_ = await self.embedder.embed([self.text_of(inputs)])
        scored = [
            (cosine(query, vector), index) for index, vector in enumerate(self._vectors) if vector
        ]
        scored = [(score, i) for score, i in scored if score >= threshold]
        scored.sort(key=lambda pair: (-pair[0], pair[1]))
        return [self._examples[i] for _, i in scored[:k]]

    async def _ensure_vectors(self) -> None:
        pending = [i for i, vector in enumerate(self._vectors) if not vector]
        if not pending:
            return
        texts = [self.text_of(self._examples[i][0]) for i in pending]
        vectors = await self.embedder.embed(texts)
        for index, vector in zip(pending, vectors, strict=True):
            self._vectors[index] = vector


class StaticExampleStore:
    """不检索、按登记顺序返回前 k 条（无 embedder 时的兜底 / 测试用）。"""

    def __init__(self) -> None:
        self._examples: list[Example] = []

    def add(self, inputs: Mapping[str, Any], output: Mapping[str, Any]) -> None:
        self._examples.append((dict(inputs), dict(output)))

    async def nearest(
        self,
        inputs: Mapping[str, Any],
        *,
        k: int = 3,
        threshold: float = 0.7,
    ) -> list[Example]:
        del inputs, threshold
        return self._examples[:k]
