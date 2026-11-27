"""评估样本数据模型（M1：以 deepeval 为主，ragas 为辅）。

**列名保持 sec 现状**（`user_input` / `response` / `reference` / `retrieved_contexts` /
`reference_contexts`），只把**结构**与 deepeval 对齐：

- 类名：`SingleTurnSample` → `LLMTestCase`，`MultiTurnSample` → `ConversationalTestCase`
- 多轮：消息元组 → **`Turn` 列表**（per-turn 的工具 / 检索 / 延迟 / 中断）
- 新增字段：`expected_labels` / `trace` / `mcp_servers` / `metadata` / `tags` / `name` / `flaky`
- 删除字段：`retrieved_context_ids` / `reference_context_ids`（无生产者也无消费者）

`Turn` 由 `sec.messages` **派生**（`turns_of()`），不再自有一套消息模型。

设计文档：docs/notes/SecGoferAgent/evaluation/开发排期.md（§一 A/B）
"""

from __future__ import annotations

import random
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from sec.evaluation.expectations import Expectations
    from sec.llm.calls import ModelCallRecord
    from sec.messages.message import AnyMessage
    from sec.observability.tracing import Span

__all__ = [
    "ConversationalTestCase",
    "classify_mcp_tools",
    "EvaluationDataset",
    "LLMTestCase",
    "MCPServer",
    "SampleRun",
    "ToolCall",
    "ToolType",
    "Turn",
    "turns_of",
]


# ── 工具调用 ────────────────────────────────────────────────────


class ToolType(StrEnum):
    """工具来源（决定 `ToolPermission` / `MCPUse` 怎么筛）。"""

    FUNCTION = "function"  # 本地 / 内置工具
    MCP = "mcp"  # 来自 MCP server


@dataclass(frozen=True, slots=True, eq=False)
class ToolCall:
    """一次工具调用。

    **相等语义**（决定 `ToolAccuracy` 怎么算）：比 `name` + `args` + `output`，
    **不比 `type`**——`type` 只区分来源，不影响「调得对不对」（与 deepeval 一致）。
    """

    name: str
    args: dict[str, Any] = field(default_factory=dict)
    type: ToolType = ToolType.FUNCTION
    output: Any = None

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ToolCall):
            return NotImplemented
        return (self.name, self.args, self.output) == (other.name, other.args, other.output)

    def __hash__(self) -> int:
        return hash((self.name, _hashable(self.args), _hashable(self.output)))


def _hashable(value: Any) -> Any:
    """把可能含 dict/list 的值变成可哈希（`ToolCall.__hash__` 用）。"""
    if isinstance(value, dict):
        return tuple(sorted((k, _hashable(v)) for k, v in value.items()))
    if isinstance(value, list | tuple):
        return tuple(_hashable(v) for v in value)
    if isinstance(value, set | frozenset):
        return frozenset(_hashable(v) for v in value)
    try:
        hash(value)
    except TypeError:
        return repr(value)
    return value


@dataclass(frozen=True, slots=True)
class MCPServer:
    """一个 MCP server 的可用清单（`ToolPermission` / `MCPUse` 的判据）。

    只保留 sec 支持的 **tools** 原语（`McpClient` 没接 resources / prompts）。
    """

    name: str
    transport: Literal["stdio", "sse", "streamable-http"] | None = None
    tools: tuple[str, ...] = ()


# ── 多轮：Turn ─────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class Turn:
    """会话中的一轮（per-turn 归属是它存在的理由）。"""

    role: Literal["user", "assistant"]
    content: str
    retrieval_context: tuple[str | RetrievedContext, ...] | None = None
    """**该轮**检索到的线索（不是整段会话的参考材料——那是
    `ConversationalTestCase.reference_contexts`）。"""
    tools_called: tuple[ToolCall, ...] | None = None
    latency_ms: float | None = None
    interrupted: bool | None = None
    """该轮是否被打断（HITL 审批场景）。"""
    metadata: dict[str, Any] | None = None


def turns_of(
    messages: Sequence[AnyMessage],
    *,
    retrieval_context: Sequence[str | RetrievedContext] = (),
) -> tuple[Turn, ...]:
    """sec 消息 → `Turn` 列表（**唯一派生入口**）。

    - `UserMessage` / `AssistantMessage` → 一轮；
    - `ToolResultMessage` **不单独成轮**，而是把结果回填到对应 `ToolCall.output`；
    - `System` / `Summary` / `Evidence` 消息不进评测轨迹（返回时跳过）。

    `retrieval_context` 归属到**最后一个 assistant 轮**（现有 run 只有全局检索列表，
    没有 per-turn 归属；per-turn 检索是 M4 的活）。
    """
    from sec.messages.message import AssistantMessage, ToolResultMessage, UserMessage

    results: dict[str, str] = {}
    for message in messages:
        if isinstance(message, ToolResultMessage):
            use_id = message.tool_use_id
            if use_id is not None:
                results[use_id] = message.text

    turns: list[Turn] = []
    for message in messages:
        if isinstance(message, UserMessage):
            turns.append(Turn(role="user", content=message.text))
        elif isinstance(message, AssistantMessage):
            calls = tuple(
                ToolCall(
                    name=use.name,
                    args=dict(use.arguments),
                    output=results.get(use.id),
                )
                for use in message.tool_uses
            )
            turns.append(
                Turn(
                    role="assistant",
                    content=message.text,
                    tools_called=calls or None,
                )
            )

    if retrieval_context and turns:
        for index in range(len(turns) - 1, -1, -1):
            if turns[index].role == "assistant":
                turns[index] = _replace_turn(
                    turns[index], retrieval_context=tuple(retrieval_context)
                )
                break
    return tuple(turns)


def _replace_turn(turn: Turn, **changes: Any) -> Turn:
    from dataclasses import replace

    return replace(turn, **changes)


@dataclass(frozen=True, slots=True)
class RetrievedContext:
    """一条**带来源**的召回片段（对齐 deepeval `RetrievedContextData`）。

    列名不变：`retrieved_contexts` 仍然可以是纯 `str`（向后兼容），
    需要「同源合并」（`ContextPrecision(batch=True)`）或引用定位时才用这个类型。

    与 `EvidenceRef` 的区别：那是检索内部结构（含 score/version/locator），
    这是**评测侧**的最小集合，只留「正文 + 来源」和可选的定位信息。
    """

    context: str
    """片段正文。"""

    source: str = ""
    """**文档级来源**（同一文档的多个 chunk 共享）：knowledge → `document_id`；
    semantic → `memory:{scope}`；episodic → `session:{session_id}`。"""

    score: float | None = None
    """检索分数（可选，审计用）。"""

    hit_id: str | None = None
    """命中的存储 id（可选，回溯原件用）。"""

    locator: str = ""
    """定位（knowledge 时：section/page/offset）。"""


def flatten_texts(
    contexts: tuple[str | RetrievedContext, ...] | list[str | RetrievedContext] | None,
) -> tuple[str, ...] | None:
    """把上下文列摊平成纯文本元组（**不认识的指标一律走这里**）。

    `RetrievedContext` 取 `.context`，`str` 原样；`None` 保持 `None`
    （「没给列」和「给了空列表」的语义不同）。
    """
    if contexts is None:
        return None
    return tuple(item.context if isinstance(item, RetrievedContext) else item for item in contexts)


def flatten_context_columns(columns: dict[str, Any]) -> dict[str, Any]:
    """把列字典里的上下文摊平（`retrieved_contexts` + 多轮的 `turns[*].retrieval_context`）。

    **只在指标不接受来源时调用**（`Metric.accepts_sources=False`）；
    这些指标拿到的永远是 `tuple[str, ...]`，其签名不需要改。
    """
    out = dict(columns)
    if out.get("retrieved_contexts") is not None:
        out["retrieved_contexts"] = flatten_texts(out["retrieved_contexts"])
    turns = out.get("turns")
    if turns:
        out["turns"] = tuple(
            turn
            if getattr(turn, "retrieval_context", None) is None
            else replace(turn, retrieval_context=flatten_texts(turn.retrieval_context))
            for turn in turns
        )
    return out


# ── 样本 ────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class LLMTestCase:
    """单轮评估样本（列名沿用 sec / ragas，结构对齐 deepeval `LLMTestCase`）。"""

    # 基础三件套
    user_input: str | None = None
    response: str | None = None
    source: str | None = None
    """被概括 / 被压缩的原文（`SummaryScore` / `CompactScore` 用；
    对应 deepeval 的 `input`、ragas 的 `reference_contexts`）。"""
    """真实输出（`RUNTIME_FILLED`：跑完才填）。"""
    reference: str | None = None

    # RAG 线索
    reference_contexts: tuple[str, ...] | None = None
    """**预期线索**：人认为答这题该用的依据。"""
    retrieved_contexts: tuple[str | RetrievedContext, ...] | None = None
    """**真实召回**：运行期采集（`RUNTIME_FILLED`）。

    元素可以是纯 `str`，也可以是 `RetrievedContext`（带 `source` / `locator`）。
    不接受来源的指标会由 runner 自动摊平成文本（见 `flatten_context_columns`）。"""

    # 工具
    tools_called: tuple[ToolCall, ...] | None = None
    reference_tool_calls: tuple[ToolCall, ...] | None = None

    # 判定口径
    expected_labels: dict[str, str] | None = None
    """`{分类器名: 期望标签}`——未声明的分类器只出标签、不计通过。"""
    expectations: Expectations | None = None
    """硬约束（`must` / `must_not`）：任一条不满足 → 整案失败（断言层判）。"""
    rubric: dict[str, str] | None = None

    # 证据与来源
    trace: Span | None = None
    """根 span（轨迹指标用；`requires_trace=True` 的指标会检查它）。"""
    mcp_servers: tuple[MCPServer, ...] | None = None

    # 元信息
    metadata: dict[str, Any] | None = None
    tags: tuple[str, ...] | None = None
    name: str | None = None
    flaky: bool = False
    error: str | None = None
    """**运行期产物**：`map()` 跑失败时的错误信息（成功为 None）。"""
    multi_responses: tuple[str, ...] | None = None

    def to_dict(self) -> dict[str, Any]:
        """排除 None 的列字典（runner 内省指标签名后按名取列）。"""
        return {
            f.name: getattr(self, f.name) for f in fields(self) if getattr(self, f.name) is not None
        }


@dataclass(frozen=True, slots=True)
class ConversationalTestCase:
    """多轮评估样本（`turns` 取代原来的 `user_input` 消息元组）。"""

    turns: tuple[Turn, ...]

    # 会话级口径
    reference: str | None = None
    reference_tool_calls: tuple[ToolCall, ...] | None = None
    reference_topics: tuple[str, ...] | None = None
    reference_contexts: tuple[str, ...] | None = None
    """整段会话该依据的材料（**不是** per-turn 的 `Turn.retrieval_context`）。"""
    rubric: dict[str, str] | None = None
    expected_labels: dict[str, str] | None = None
    expectations: Expectations | None = None

    # 模拟器输入（M4）
    scenario: str | None = None
    user_description: str | None = None
    expected_outcome: str | None = None
    chatbot_role: str | None = None

    # 证据与来源
    trace: Span | None = None
    mcp_servers: tuple[MCPServer, ...] | None = None

    # 元信息
    metadata: dict[str, Any] | None = None
    tags: tuple[str, ...] | None = None
    name: str | None = None
    flaky: bool = False

    def __post_init__(self) -> None:
        if not self.turns:
            raise ValueError("ConversationalTestCase.turns must not be empty")

    def to_dict(self) -> dict[str, Any]:
        return {
            f.name: getattr(self, f.name) for f in fields(self) if getattr(self, f.name) is not None
        }


@dataclass(frozen=True, slots=True)
class EvaluationDataset:
    """一组评估样本。**一批不能混单轮与多轮**（deepeval 也这么限制）。"""

    name: str
    samples: tuple[LLMTestCase | ConversationalTestCase, ...] = ()

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("EvaluationDataset.name must be nonempty")
        kinds = {type(s) for s in self.samples}
        if len(kinds) > 1:
            raise ValueError(
                "一批数据集不能混单轮与多轮样本："
                f"{sorted(k.__name__ for k in kinds)}（混批会让指标校验的错误信息无法读懂）"
            )

    def __len__(self) -> int:
        return len(self.samples)

    @property
    def failed(self) -> int:
        """`map()` / `run_eval()` 跑失败的样本数（`LLMTestCase.error` 非空）。"""
        return sum(1 for s in self.samples if getattr(s, "error", None) is not None)

    @property
    def errors(self) -> tuple[tuple[str, str], ...]:
        """`(样本名, 错误信息)`——哪条没跑成功，可直接打印。"""
        out: list[tuple[str, str]] = []
        for index, sample in enumerate(self.samples):
            error = getattr(sample, "error", None)
            if error is None:
                continue
            label = getattr(sample, "name", None) or getattr(sample, "user_input", "")
            out.append((str(label or f"#{index}"), str(error)))
        return tuple(out)

    @classmethod
    def from_rows(
        cls,
        name: str,
        rows: Iterable[Mapping[str, Any]],
        *,
        column_map: Mapping[str, str] | None = None,
        kind: Literal["single", "multi"] = "single",
    ) -> EvaluationDataset:
        """从「列字典」构造数据集（CSV / JSON 行可以直接进来）。

        `column_map` 把自定义列名映射到标准列名（`{"问题": "user_input"}`）。
        未声明的列**直接报错**——防止拼写错误静默丢数据。

        `kind="multi"` 时 `turns` 必须是 `Turn` 实例的列表。
        """
        from sec.evaluation.validation import (
            ALL_COLUMNS,
            MULTI_COLUMNS,
            SINGLE_COLUMNS,
            remap_columns,
        )

        known = MULTI_COLUMNS if kind == "multi" else SINGLE_COLUMNS
        sample_cls: type[LLMTestCase] | type[ConversationalTestCase] = (
            ConversationalTestCase if kind == "multi" else LLMTestCase
        )
        out: list[LLMTestCase | ConversationalTestCase] = []
        for index, row in enumerate(rows):
            columns = remap_columns(row, column_map or {})
            unknown = sorted(set(columns) - ALL_COLUMNS)
            if unknown:
                raise ValueError(f"第 {index} 行: 未知列 {unknown}（合法列 {sorted(known)}）")
            out.append(sample_cls(**{k: _coerce_column(k, v) for k, v in columns.items()}))
        return cls(name, tuple(out))

    @classmethod
    def from_csv(
        cls,
        path: str,
        *,
        column_map: Mapping[str, str] | None = None,
        delimiter: str = "|",
        kind: Literal["single", "multi"] = "single",
        name: str | None = None,
    ) -> EvaluationDataset:
        """从 CSV 建数据集（列表列按 `delimiter` 切分）。

        `column_map` 把自定义列名映射到标准列名（`{"问题": "user_input"}`）——
        比 deepeval 的十来个 `*_col_name` 参数省事。
        """
        from sec.evaluation.serialization import read_csv, rows_from_mapping

        if kind == "multi":
            raise ValueError(
                "CSV 表达不了 Turn 结构（工具调用/检索线索是嵌套的）；多轮请用 from_jsonl"
            )
        rows = rows_from_mapping(read_csv(path), delimiter=delimiter)
        return cls.from_rows(name or Path(path).stem, rows, column_map=column_map, kind=kind)

    @classmethod
    def from_jsonl(
        cls,
        path: str,
        *,
        column_map: Mapping[str, str] | None = None,
        delimiter: str = "|",
        kind: Literal["single", "multi"] = "single",
        name: str | None = None,
    ) -> EvaluationDataset:
        """从 JSONL 建数据集（列表本来就是列表，`delimiter` 只对字符串列生效）。"""
        from sec.evaluation.serialization import read_jsonl, rows_from_mapping

        rows = rows_from_mapping(read_jsonl(path), delimiter=delimiter)
        return cls.from_rows(name or Path(path).stem, rows, column_map=column_map, kind=kind)

    def to_jsonl(self, path: str, *, include_responses: bool = True) -> str:
        """写 JSONL；`include_responses=False` 只存输入与期望（**黄金集的标准形态**）。"""
        from sec.evaluation.serialization import write_jsonl

        return str(write_jsonl(self, path, include_responses=include_responses))

    def to_csv(self, path: str, *, include_responses: bool = True) -> str:
        """写 CSV；`include_responses=False` 只存输入与期望。"""
        from sec.evaluation.serialization import write_csv

        return str(write_csv(self, path, include_responses=include_responses))

    async def map(
        self,
        app: Callable[[LLMTestCase], str | Awaitable[str]],
        *,
        max_concurrency: int = 4,
        overwrite: bool = False,
        timeout_per_case: float | None = None,
    ) -> EvaluationDataset:
        """**驱动层**：跑你的应用把 `response` 填进去（返回**新**数据集）。

        | 项 | 行为 |
        | --- | --- |
        | 并发 | `max_concurrency`（默认 4） |
        | 失败 | 该条 `response=None` + `error`，**不中断整批** |
        | 幂等 | 已有 `response` 的默认跳过（`overwrite=True` 强制重跑） |
        | 同步/异步 | 回调可以是 `def` 或 `async def` |

        多轮样本原样透传（模拟/预录由调用方负责）。
        """
        import asyncio as _asyncio
        import inspect as _inspect

        if max_concurrency < 1:
            raise ValueError("max_concurrency must be >= 1")

        semaphore = _asyncio.Semaphore(max_concurrency)

        async def _one(index: int, sample: LLMTestCase | ConversationalTestCase):
            if isinstance(sample, ConversationalTestCase):
                return index, sample
            if sample.response and not overwrite:
                return index, sample
            async with semaphore:
                try:
                    coro_or_value = app(sample)
                    if _inspect.isawaitable(coro_or_value):
                        if timeout_per_case is None:
                            value = await coro_or_value
                        else:
                            async with _asyncio.timeout(timeout_per_case):
                                value = await coro_or_value
                    else:
                        value = coro_or_value
                except TimeoutError:
                    return index, replace(
                        sample, response=None, error=f"超时（>{timeout_per_case}s）"
                    )
                except Exception as exc:  # noqa: BLE001 — 单条失败不中断
                    return index, replace(
                        sample, response=None, error=f"{type(exc).__name__}: {exc}"
                    )
            # 回调只能返回 `str`（回填 response）或一个样本（替换它）。
            # 以前不校验：`map(lambda case: case)` 这种写法会把 LLMTestCase 塞进
            # `response`，直到指标里 `json.dumps` 才炸（实测：Object of type
            # LLMTestCase is not JSON serializable）。
            if isinstance(value, LLMTestCase | ConversationalTestCase):
                return index, replace(value, error=None)
            if value is not None and not isinstance(value, str):
                raise TypeError(_map_type_error(value, sample))
            return index, replace(sample, response=value, error=None)

        pairs = await _asyncio.gather(*(_one(i, s) for i, s in enumerate(self.samples)))
        ordered = [sample for _, sample in sorted(pairs, key=lambda pair: pair[0])]
        return type(self)(self.name, tuple(ordered))

    def split(
        self,
        test_size: float = 0.2,
        *,
        seed: int = 42,
        stratify_key: str | None = None,
    ) -> tuple[EvaluationDataset, EvaluationDataset]:
        """拆成 `(train, test)`——**校准集拆分、合成集分家都靠它**。

        `seed` 固定 → 同一数据集永远拆出同样两份（不可复现的拆分会让 κ /
        `pass_rate` 变成噪声）。`stratify_key` 传字段名（如 `"reference"`）做分层。

        Raises:
            ValueError: `test_size` 不在 `(0, 1)` 内。
        """
        if not 0.0 < test_size < 1.0:
            raise ValueError("test_size must be in (0, 1)")

        total = len(self.samples)
        if total < 2:
            return self, type(self)(f"{self.name}@test", ())

        rng = random.Random(seed)
        wanted = max(1, round(total * test_size))
        test_idx: set[int]

        if stratify_key is None:
            indices = list(range(total))
            rng.shuffle(indices)
            test_idx = set(indices[: min(total - 1, wanted)])
        else:
            buckets: dict[Any, list[int]] = {}
            for i, sample in enumerate(self.samples):
                buckets.setdefault(getattr(sample, stratify_key, None), []).append(i)
            test_idx = set()
            for key in sorted(buckets, key=repr):
                group = buckets[key]
                rng.shuffle(group)
                # 单元素层不拆（拆了 train 或 test 就空了）
                take = max(0, min(len(group) - 1, round(len(group) * test_size)))
                test_idx.update(group[:take])
            if not test_idx:
                test_idx = {rng.randrange(total)}

        train = tuple(s for i, s in enumerate(self.samples) if i not in test_idx)
        test = tuple(s for i, s in enumerate(self.samples) if i in test_idx)
        return type(self)(self.name, train), type(self)(f"{self.name}@test", test)


@dataclass(frozen=True, slots=True)
class SampleRun:
    """跑一次 Agent 的产物：填好的样本 + 动态元数据（sec 扩展）。"""

    sample: LLMTestCase
    conversation: ConversationalTestCase | None = None
    trace: Span | None = None
    """run 结束时的根 span（`run_sample` 自动回填；`requires_trace` 指标用它）。"""
    model_calls: tuple[ModelCallRecord, ...] = ()
    duration_ms: float = 0.0
    error: str | None = None

    @property
    def failed(self) -> bool:
        """运行失败（区别于「分数低」）。"""
        return self.error is not None


def classify_mcp_tools(
    case: LLMTestCase,
    servers: Sequence[MCPServer] | None = None,
) -> LLMTestCase:
    """把 `tools_called` 里属于 MCP server 的调用标成 `type=MCP`。

    两个判据（按优先级）：

    1. `servers[i].tools` 里出现了这个名字（精确匹配）；
    2. 回退到 **`{server}__` 前缀**——sec 的 `McpClient.list_tools(prefix="{server}__")`
       默认就带这个前缀，所以即使清单没声明也能分类。

    Args:
        case: 单轮样本（冻结对象，返回**新的**）。
        servers: 可用清单；不传则用 `case.mcp_servers`。

    Returns:
        新的 `LLMTestCase`；`tools_called` 里匹配项 `type=ToolType.MCP`。
    """
    from dataclasses import replace as _replace

    resolved = servers if servers is not None else case.mcp_servers
    if not resolved or not case.tools_called:
        return case

    known = {tool for server in resolved for tool in server.tools}
    prefixes = tuple(f"{server.name}__" for server in resolved)

    def _is_mcp(name: str) -> bool:
        if name in known:
            return True
        return any(name.startswith(prefix) for prefix in prefixes)

    calls = tuple(
        _replace(call, type=ToolType.MCP) if _is_mcp(call.name) else call
        for call in case.tools_called
    )
    return _replace(case, tools_called=calls)


#: 列表里装 `ToolCall` 的列——JSON / 行字典给出来的是 `{"name": …, "args": {…}}`。
_TOOL_CALL_COLUMNS = frozenset({"tools_called", "reference_tool_calls"})


def _map_type_error(value: Any, sample: object) -> str:
    """`map()` 回调返回了不该返回的东西——按**最可能的写法错误**给具体建议。"""
    head = (
        "map() 的回调必须返回 str（回填 response）或 LLMTestCase/"
        f"ConversationalTestCase，收到 {type(value).__name__}"
    )
    if hasattr(value, "final") and hasattr(value, "messages"):
        return (
            head + "。你返回的是 `Agent.run()` 的 RunResult——两种改法：\n"
            '  ① 自己取文本：return run.final.text if run.final else ""\n'
            "  ② 更省事：用 `run_eval(dataset, agent=agent, settings=...)`，"
            "它还会回填 tools_called / trace / 多轮 turns"
        )
    if hasattr(value, "text") and hasattr(value, "role"):
        return head + "。看起来是 Message——请返回 `message.text`。"
    return head


#: 允许出现 `RetrievedContext` 的列（JSONL 里是 `[{context, source, ...}]`）。
_CONTEXT_COLUMNS = frozenset({"retrieved_contexts", "retrieval_context"})


def _coerce_column(key: str, value: Any) -> Any:
    """按列类型归一（列表 → tuple；工具调用列 → `ToolCall` 元组）。

    `retrieved_contexts` / `retrieval_context` 里的 dict 会被还原成
    `RetrievedContext`（JSONL 往返保留来源；纯字符串仍原样）。
    """
    if key in _TOOL_CALL_COLUMNS:
        from sec.evaluation.serialization import coerce_tool_calls

        return coerce_tool_calls(value)
    if key in _CONTEXT_COLUMNS:
        return _coerce_contexts(value)
    return _coerce_list(value)


def _coerce_contexts(value: Any) -> Any:
    """上下文列：字符串保持不变，dict → `RetrievedContext`。"""
    if not isinstance(value, list | tuple):
        return value
    out: list[str | RetrievedContext] = []
    for item in value:
        if isinstance(item, Mapping):
            out.append(
                RetrievedContext(
                    context=str(item.get("context") or ""),
                    source=str(item.get("source") or ""),
                    score=item.get("score"),
                    hit_id=item.get("hit_id"),
                    locator=str(item.get("locator") or ""),
                )
            )
        else:
            out.append(item)
    return tuple(out)


def _coerce_list(value: Any) -> Any:
    """列字典里的 list 转 tuple（`from_rows` 用：JSON / CSV 只给得出 list）。"""
    if isinstance(value, list):
        return tuple(value)
    return value
