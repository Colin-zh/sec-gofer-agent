"""合成测试集（单跳）：文档 → 候选样本（`question` + `reference` + `reference_contexts`）。

**为什么需要**：回归集从哪来？手写 `Case` 是瓶颈。合成把「已有文档」变成
「能跑的候选用例」，量的瓶颈就从人力变成算力。

**边界（很重要）**：

> 合成出来的是**候选**，不是真值。

LLM 生成的 `reference` 会幻觉（与源 chunk 不符）。所以：

1. `SynthesisResult.verified` 恒为 `False`——调用方必须自己核验后才进回归集。
2. `provenance` 逐条记录来源（哪个文档、哪个 chunk、哪个 chunk_hash、哪個模型），
   核验时能一键回到原文。
3. **不要**把合成集当 train/test 拆分的 test 用——同一批 chunk 出的题会泄漏。

单跳 = 一个 chunk 出一道题（答案只靠该 chunk）。多跳（跨 chunk 推理）需要实体
关系图，留到单跳不够用时再做（见 [[ragas借鉴规划]] ②）。

设计文档：docs/notes/SecGoferAgent/ragas借鉴规划.md（②）
"""

from __future__ import annotations

import asyncio
import hashlib
import random
import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING

from sec.cognition.knowledge.ingestion import content_hashes
from sec.evaluation.sample import EvaluationDataset, LLMTestCase
from sec.llm.calls import CallKind, call_kind
from sec.messages.message import Message
from sec.prompt import SchemaPrompt, from_dict, parse_json
from sec.utils.text import split_text

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sec.cognition.knowledge.models import Document
    from sec.llm.base import ModelProvider

__all__ = [
    "ChunkInput",
    "Provenance",
    "QAPair",
    "QAPairs",
    "QuestionPrompt",
    "SingleHopSynthesizer",
    "Evolution",
    "SynthesisConfig",
    "SynthesisResult",
]


# ── 提示词 ──────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class ChunkInput:
    """出题的输入：一个资料片段 + 要几道题。"""

    text: str
    count: int


@dataclass(frozen=True, slots=True)
class QAPair:
    question: str
    answer: str


@dataclass(frozen=True, slots=True)
class QAPairs:
    pairs: list[QAPair]


class QuestionPrompt(SchemaPrompt["ChunkInput", "QAPairs"]):
    """从单个片段出问答题（约束「只靠该片段可答」）。"""

    input_model = ChunkInput
    output_model = QAPairs
    instruction = (
        "你是测试用例编写者。根据给定资料片段（text 字段），出 count 道问答题：\n"
        "1. 问答题必须**只靠该片段**就能回答，不需要外部知识；\n"
        "2. 答案必须简短，且能在片段中逐字找到依据，不要改写、不要推测；\n"
        "3. 问题要像真实用户会问的话，不要出现「片段」「上文」「根据资料」这类词；\n"
        "4. 不同问题之间不要重复。"
    )


# ── 配置与产物 ──────────────────────────────────────────────────


class Evolution(StrEnum):
    """出题变体（deepeval `PromptEvolution` 的 sec 版，六种）。"""

    REASONING = "reasoning"
    CONCRETIZING = "concretizing"
    CONSTRAINED = "constrained"
    COMPARATIVE = "comparative"
    HYPOTHETICAL = "hypothetical"
    IN_BREADTH = "in_breadth"


_EVOLUTION_HINTS: dict[Evolution, str] = {
    Evolution.REASONING: "题目要求推理两步以上（如先判断条件再给结论）",
    Evolution.CONCRETIZING: "题目给出具体时间/对象等细节，而不是泛指",
    Evolution.CONSTRAINED: "题目附加一个明确约束（只能依据片段、不得推测）",
    Evolution.COMPARATIVE: "题目要求比较两个对象的差异",
    Evolution.HYPOTHETICAL: "题目以「如果…会怎样」的假设形式提出",
    Evolution.IN_BREADTH: "题目覆盖片段里一个较小但重要的细节",
}


@dataclass(frozen=True, slots=True)
class SynthesisConfig:
    """合成参数。"""

    questions_per_chunk: int = 2
    evolution: tuple[Evolution, ...] = ()
    """出题变体（空 = 直出，不加变体）。"""
    chunk_size: int = 800
    max_chunks: int | None = None
    seed: int = 42
    max_concurrency: int = 4

    def __post_init__(self) -> None:
        if self.questions_per_chunk < 1:
            raise ValueError("questions_per_chunk must be >= 1")
        if self.chunk_size < 1:
            raise ValueError("chunk_size must be >= 1")
        if self.max_concurrency < 1:
            raise ValueError("max_concurrency must be >= 1")


@dataclass(frozen=True, slots=True)
class Provenance:
    """一条候选样本的来源（核验时用它回到原文）。"""

    document_id: str
    document_version: str
    chunk_index: int
    chunk_hash: str
    synthesizer: str = "single_hop"
    generator_model: str = ""


@dataclass(frozen=True, slots=True)
class SynthesisResult:
    """合成产物：候选数据集 + 逐条来源。

    `dataset.samples[i]` 与 `provenance[i]` 一一对应。
    """

    dataset: EvaluationDataset
    provenance: tuple[Provenance, ...]
    skipped: int = 0
    """LLM 输出无法解析或校验失败的片段数（不中断整批）。"""

    @property
    def verified(self) -> bool:
        """恒为 `False`：合成结果**未经核验**，不能直接当回归集。"""
        return False

    def render(self) -> str:
        lines = [
            f"合成候选：{len(self.dataset)} 条（未核验 · 跳过 {self.skipped} 个片段）",
        ]
        for i, item in enumerate(self.provenance[:5], 1):
            lines.append(
                f"  {i}. {item.document_id}#chunk-{item.chunk_index} "
                f"({item.chunk_hash[:8]}) via {item.generator_model}"
            )
        if len(self.provenance) > 5:
            lines.append(f"  … 其余 {len(self.provenance) - 5} 条")
        return "\n".join(lines)


# ── 生成器 ──────────────────────────────────────────────────────


class SingleHopSynthesizer:
    """单跳合成：切块 → 逐块出题 → 去重 → 截断到 `size`。

    切块复用 `utils.text.split_text`（与知识录入同一套），不另造一套切分——
    切法不一致会让「合成集」和「入库数据」对不上。
    """

    def __init__(self, provider: ModelProvider, *, model: str = "") -> None:
        self.provider = provider
        self.model = model or str(getattr(provider, "model", "") or type(provider).__name__)
        self.prompt = QuestionPrompt()

    async def generate(
        self,
        documents: Sequence[Document],
        *,
        size: int,
        config: SynthesisConfig | None = None,
    ) -> SynthesisResult:
        """生成至多 `size` 条候选样本。

        Args:
            documents: 源文档（`cognition.knowledge.models.Document`）。
            size: 目标条数；片段不够时会少于它。
            config: 合成参数。

        Raises:
            ValueError: `size < 1` 或 `documents` 为空。
        """
        if size < 1:
            raise ValueError("size must be >= 1")
        if not documents:
            raise ValueError("documents 为空：没有可合成的资料")

        cfg = config or SynthesisConfig()
        chunks = _chunks_of(documents, cfg)
        if not chunks:
            raise ValueError("切块后没有任何片段（文档内容为空？）")

        semaphore = asyncio.Semaphore(cfg.max_concurrency)

        async def _one(piece: _Piece) -> list[QAPair] | None:
            async with semaphore:
                return await self._ask(piece, cfg)

        answers = await asyncio.gather(*(_one(piece) for piece in chunks))

        samples: list[LLMTestCase] = []
        provenance: list[Provenance] = []
        seen_questions: set[str] = set()
        skipped = sum(1 for pairs in answers if pairs is None)

        for piece, pairs in zip(chunks, answers, strict=True):
            for pair in pairs or ():
                question = pair.question.strip()
                answer = pair.answer.strip()
                if not question or not answer:
                    continue
                key = _normalize(question)
                if key in seen_questions:
                    continue
                seen_questions.add(key)
                samples.append(
                    LLMTestCase(
                        user_input=question,
                        reference=answer,
                        reference_contexts=(piece.text,),
                    )
                )
                provenance.append(
                    Provenance(
                        document_id=piece.document_id,
                        document_version=piece.document_version,
                        chunk_index=piece.index,
                        chunk_hash=piece.hash,
                        generator_model=self.model,
                    )
                )
                if len(samples) >= size:
                    return SynthesisResult(
                        dataset=EvaluationDataset("synthesized", tuple(samples)),
                        provenance=tuple(provenance),
                        skipped=skipped,
                    )

        return SynthesisResult(
            dataset=EvaluationDataset("synthesized", tuple(samples)),
            provenance=tuple(provenance),
            skipped=skipped,
        )

    async def _ask(self, piece: _Piece, cfg: SynthesisConfig) -> list[QAPair] | None:
        """对一个片段出题；解析失败返回 `None`（计入 skipped，不中断）。"""
        prompt = self.prompt.to_string(ChunkInput(text=piece.text, count=cfg.questions_per_chunk))
        if cfg.evolution:
            hints = "；".join(_EVOLUTION_HINTS[item] for item in cfg.evolution)
            prompt = f"{prompt}\n\n出题变体要求：{hints}"
        with call_kind(CallKind.EVALUATION_SYNTHESIS):
            response = await self.provider.complete([Message.user(prompt)])
        data = parse_json(response.text or "")
        if data is None:
            return None
        try:
            parsed = from_dict(QAPairs, data)
        except Exception:  # noqa: BLE001 — 一条脏输出不该毁掉整批
            return None
        return list(parsed.pairs)


# ── 内部 ────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class _Piece:
    """一个等待出题的片段。"""

    text: str
    document_id: str
    document_version: str
    index: int
    hash: str = field(default="")


def _chunks_of(documents: Sequence[Document], cfg: SynthesisConfig) -> list[_Piece]:
    pieces: list[_Piece] = []
    for document in documents:
        texts = split_text(document.text, cfg.chunk_size)
        hashes = content_hashes(texts)
        for index, (text, digest) in enumerate(zip(texts, hashes, strict=True)):
            pieces.append(
                _Piece(
                    text=text,
                    document_id=document.document_id,
                    document_version=document.version,
                    index=index,
                    hash=digest,
                )
            )
    if cfg.max_chunks is not None and len(pieces) > cfg.max_chunks:
        rng = random.Random(cfg.seed)
        picked = sorted(rng.sample(range(len(pieces)), cfg.max_chunks))
        pieces = [pieces[i] for i in picked]
    return pieces


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def _sha(text: str) -> str:  # pragma: no cover — 保留给外部复用
    return hashlib.sha256(text.encode()).hexdigest()
