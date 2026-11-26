"""Hook 机制：统一事件系统。

事件对象自带 type（字符串，对齐 pi），Event 门面提供工厂方法与事件名常量，
EventBus 提供 on（订阅）与 dispatch（派发）。handler 签名 (event, ctx)。

为可观测性预留：每个事件对象带 timestamp（tracing 算耗时），
HookContext 带 trace_id（tracing 关联 span）。
"""

from __future__ import annotations

import contextvars
import dataclasses
import inspect
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import Any, Literal, overload

from sec.utils.id import new_trace_id
from sec.utils.logging import bind, get_logger
from sec.utils.redact import redact, redact_mapping

# 当前正在执行的工具 id（loop 设置，span() 用它决定 parent）
_CURRENT_TOOL: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "sec_current_tool", default=None
)


@contextmanager
def bind_current_tool(tool_use_id: str) -> Generator[None, None, None]:
    """标记「当前正在执行哪个工具」，供工具内的 span() 挂到工具 span 下。"""
    token = _CURRENT_TOOL.set(tool_use_id)
    try:
        yield
    finally:
        _CURRENT_TOOL.reset(token)


def current_tool() -> str | None:
    return _CURRENT_TOOL.get()


@dataclass(frozen=True, slots=True)
class Block:
    """干预决策：拦截。可携带替代结果。

    refrain=True：禁止继续（停止整个 run，如注入/毒性）；
    refrain=False：拦截单条（如格式 reject，模型可重试）。
    """

    reason: str = ""
    replacement: Any = None
    refrain: bool = False
    suspended: bool = False
    """`ask` 挂起：**不写** tool_result，等 `approve()` / `deny()` 补。

    区别：普通 Block 会写 `[blocked] reason` 让模型重试；挂起必须让 session 树
    **暂时不完整**（tool_use 无结果），否则 approve 时会写第二条结果、
    同一个 tool_use 出现两条 tool_result，下次请求 provider 直接 400。
    """


@dataclass(frozen=True, slots=True)
class HookContext:
    """handler 运行时上下文（最小必要注入，后续可扩展 ui / executeTool 等）。"""

    session: Any = None
    progress: Any = None
    cancel: Any = None
    store: Any = None  # 会话存储（审批挂起时 update_status / set_pending_approval）
    trace_id: str | None = None  # 一次 run 的唯一标识（tracing 关联 span）


# ---- notify 型事件（7 个）----


@dataclass(frozen=True, slots=True)
class AgentStartEvent:
    type: Literal["agent_start"] = field(default="agent_start", init=False)
    system_prompt: str = ""
    """这次 run 的系统提示词（trace 页最外层显示用）。

    截断由 `tracing` 侧控制 —— 调用方给全文。"""
    task: str = ""
    """用户这一次的输入（等于 `run(task=)` 的值，`input` 事件改写后取改写版）。"""
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class TurnStartEvent:
    """进入外层用户 turn；turn 为本次 run 内的序号。"""

    type: Literal["turn_start"] = field(default="turn_start", init=False)
    turn: int
    input: str = ""
    """本轮的用户输入（初始 task / follow-up）。recorder 写进 turn span 的
    `attrs.input`，否则 trace 里只有第一个 task 有落点，follow-up 找不到（实测）。"""
    agent: str = ""
    """当前 agent 名。handoff 后换成目标 agent —— trace 的 turn span 用它记
    「这段是谁在跑」，否则交接后的 turn 分不清是谁。"""
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class TurnSteeringEvent:
    """turn 中途的用户输入（`steer` 投递，不新开 turn）。"""

    type: Literal["turn_steering"] = field(default="turn_steering", init=False)
    text: str
    turn: int
    timestamp: float = field(default_factory=time.time)
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class ProviderStreamEvent:
    type: Literal["provider_stream_event"] = field(default="provider_stream_event", init=False)
    kind: str
    data: Any
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class MessageStartEvent:
    type: Literal["message_start"] = field(default="message_start", init=False)
    role: str
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class ToolExecutionStartEvent:
    type: Literal["tool_execution_start"] = field(default="tool_execution_start", init=False)
    tool_use_id: str
    name: str
    arguments: dict[str, Any]
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class ToolExecutionEndEvent:
    type: Literal["tool_execution_end"] = field(default="tool_execution_end", init=False)
    tool_use_id: str
    is_error: bool
    name: str = ""
    result_preview: str = ""  # 结果/错误摘要（供 tracing 复现失败原因）
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class AgentEndEvent:
    type: Literal["agent_end"] = field(default="agent_end", init=False)
    stop_reason: str = ""
    output: str = ""
    #: 哪个 run 结束了。**子 run（`as_tool`）也会发这条事件**，消费者必须能
    #: 区分 —— 否则子 run 结束就会触发「把父 run 落库」，存下来的是半成品
    #: （树上还没 `investigate`/`agent:xxx`）。
    session_id: str = ""
    """这次 run 最终产出的模型文本（trace 页最外层 `Output`）。"""
    """`stop` / `max_steps` / `blocked` / `refrain` / `cancelled` / `error`。

    **没有它前端只能看到「模型突然不说话了」** —— `max_steps` 时尤其明显
    （实测：用户以为坏掉了，其实是步数用尽没产出最终回答）。"""
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class AfterCompactEvent:
    type: Literal["session_after_compact"] = field(default="session_after_compact", init=False)
    tokens_before: int
    tokens_after: int
    summary: str
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class CompactFailedEvent:
    type: Literal["session_compact_failed"] = field(default="session_compact_failed", init=False)
    reason: str
    error_message: str | None = None
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class RetrieveStartedEvent:
    type: Literal["retrieve_started"] = field(default="retrieve_started", init=False)
    query_hash: str  # 检索词哈希（脱敏）
    query: str = ""
    """检索词明文（**截断 200 字**）。

    `query_hash` 只够做关联，看不出「查了什么」—— trace 页要能排查就得有明文。
    trace 表里本来就存着 llm 的完整 prompt，这里的泄露面没有变大。"""
    source: str = "memory"
    """检索来源：`memory` / `knowledge` / `memory+knowledge`。

    **会话关掉记忆后只剩知识库**，再写 `memory` 会让人以为开关没生效。"""
    filters: tuple[str, ...] = ()  # 过滤条件（scope/type）
    corpus_version: str | None = None  # 语料版本号
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class RetrievedHit:
    """一条检索命中（**结构化**，不是拼好的字符串）。

    和 `RetrieveCompletedEvent.documents` 的区别：那里只有截断的正文，
    这里带 id / 分数 / 来源，评测侧要靠它做「同源 chunk 合并」
    （deepeval 的 `RetrievedContextData.source`）与证据定位。
    """

    id: str
    content: str
    score: float
    source_kind: str
    """`semantic`（事实记忆）/ `episodic`（情景）/ `knowledge`（知识库）。"""

    source: str = ""
    """**文档级来源**：knowledge → `document_id`；semantic → `memory:{scope}`；
    episodic → `session:{session_id}`。空串表示来源未知（退化成每条独立）。"""

    locator: str = ""
    """定位（knowledge 时：section/page/offset）。"""

    source_version: str = ""
    """版本（knowledge 时的 `document_version`）。"""


@dataclass(frozen=True, slots=True)
class RetrieveCompletedEvent:
    type: Literal["retrieve_completed"] = field(default="retrieve_completed", init=False)
    status: str  # ok / empty / failed
    result_ids: tuple[str, ...]  # 命中的记录 ID
    scores: tuple[float, ...]  # 对应分数
    latency: float  # 检索耗时（秒）
    result_count: int  # 命中总数
    source: str = "memory"
    """检索来源：`memory` / `knowledge` / `memory+knowledge`。

    **会话关掉记忆后只剩知识库**，再写 `memory` 会让人以为开关没生效。"""
    scopes: tuple[str, ...] = ()  # 本次检索的归属范围（审计用）
    query_hash: str = ""
    """和 `retrieve_started` 配对用。**没有它就配不上** —— `tracing` 靠
    `pop(query_hash)` 取回 started 建的那个 builder，取不到会兜底新建一个，
    于是 started 上记的 `query` / `source` 全丢（实测：检索词一直看不着）。"""
    hits: tuple[RetrievedHit, ...] = ()
    """命中的**结构化记录**（与 `result_ids` 同序，且**已去重**）。

    评测侧优先用它：既能拿到完整正文（`documents` 截断 200 字），也能拿到
    `source`（同源合并）与 `locator`（引用定位）。取不到时退化成只用 `documents`。
    """

    documents: tuple[str, ...] = ()
    """命中的**文本内容**（与 `result_ids` 同序，截断 200 字，供 trace 展示）。

    默认空：不是所有来源都带正文（`Memory` 只回 ID）。
    RAG 类评估指标（`Faithfulness` / `ContextPrecision`）需要它，
    由检索侧或 `attach` 侧填充。
    """
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


# ---- actionable 型事件（10 个）----


@dataclass(frozen=True, slots=True)
class InputEvent:
    type: Literal["input"] = field(default="input", init=False)
    text: str
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class BeforeAgentStartEvent:
    type: Literal["before_agent_start"] = field(default="before_agent_start", init=False)
    system_prompt: str
    tools: tuple[Any, ...]
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class ContextEvent:
    type: Literal["context"] = field(default="context", init=False)
    messages: tuple[Any, ...]
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class BeforeProviderRequestEvent:
    type: Literal["before_provider_request"] = field(default="before_provider_request", init=False)
    messages: tuple[Any, ...]
    tools: tuple[Any, ...]
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class MessageEndEvent:
    type: Literal["message_end"] = field(default="message_end", init=False)
    message: Any
    ttft_ms: float | None = None  # 首 token 延迟（任意类型，标准 TTFT）
    ttfr_ms: float | None = None  # 首正文 token 延迟（答案开始，标准 TTFR）
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class ModelCallEvent:
    """一次完成的 LLM 调用（主对话与辅助调用统一）。"""

    type: Literal["model_call"] = field(default="model_call", init=False)
    kind: str = ""
    provider: str = ""
    model: str = ""
    usage: Any = None
    latency_ms: float | None = None
    input: str = ""
    """发给模型的 messages（**已脱敏 + 截断**）。

    只有 `TraceRecorder(record_io=True)` 时才由 provider 填 —— 全量 prompt 可能
    几万 token，而且可能含用户隐私。默认记到 4000 字/字段（system 500 字）。"""
    output: str = ""
    """模型回复正文 + 工具调用名（同样脱敏截断）。"""
    reasoning: str = ""
    """模型的推理 / 思维链（脱敏截断）。轨迹类指标抽「计划」靠它。"""
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class SpanStartEvent:
    """自定义 span 开始（用户业务代码打点用，tracing 消费）。"""

    type: Literal["span_start"] = field(default="span_start", init=False)
    span_id: str = ""
    name: str = ""
    kind: str = "custom"
    """span 分类：`custom`（用户业务打点）/ `maintenance`（记忆·技能维护内部：
    git 操作、embedding）。**别让所有内部步骤都堆进 custom**，否则左栏的
    kind 筛选器里一半节点都是同一种颜色，看不出结构。"""
    parent_id: str | None = None
    attrs: dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class SpanEndEvent:
    """自定义 span 结束。"""

    type: Literal["span_end"] = field(default="span_end", init=False)
    span_id: str = ""
    is_error: bool = False
    attrs: dict[str, Any] = field(default_factory=dict)
    """**退出时才知道**的参数（结果 / 条目数 / commit hash）。

    `span_start` 时只有入参，像 `git.revision` 这种「返回值才有信息」的步骤
    得在这里补 —— 不补的话 trace 上只看到一个「有耗时但什么都不知道」的条。"""
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class GuardrailTriggeredEvent:
    """某个护栏（validator）拦下/修改了一段内容。

    **不是** 决策事件（它的 handler 不该再返回 `Block`）—— 纯通知，给 UI 和统计用。
    """

    type: Literal["guardrail_triggered"] = field(default="guardrail_triggered", init=False)
    validator: str = ""
    """validator 类名，如 `BanList`。"""
    on: str = ""
    """挂载点事件名（`input` / `message_end` / `tool_call` …）。"""
    action: str = ""
    """采取了什么动作：`fix` / `reject` / `refrain` / `ask` / `noop`。"""
    reason: str = ""
    """validator 给的原因（如「含禁词」「长度超过 1000」）。"""
    changed: bool = False
    """`fix` 时内容是否真的变了（`reject` 必然是 False）。"""
    input: str = ""
    """**被校验的原文**（截断）。和 `text` 配对看「改了什么」。"""
    text: str = ""
    """`fix` 之后的**新内容**（空 = 没改/不可展示）。

    前端拿它把用户刚提交的那条气泡就地替换掉 —— 用户输入完立刻看到
    「被改成了什么」，不用等 `run_end` 之后从 DB 重新拉。"""
    instance_id: str = ""
    """触发器所属**实例**（`BanList@2`）。同一 validator 配多次时靠它区分。
    空 = 没有实例标识（SDK 直调 `Guardrails` 时）。"""
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class MemoryMaintenanceEvent:
    """记忆整理进度（纯通知，不参与决策）。

    `stage` 是 `start` / `done` / `failed`；`target` 区分事实记忆和程序记忆。
    """

    type: Literal["memory_maintenance"] = field(default="memory_maintenance", init=False)
    stage: str = "start"
    """`start` / `done` / `failed`。"""
    target: str = "facts"
    """`facts`（长期事实记忆）/ `procedural`（程序记忆）。"""
    turns: int = 0
    """本次要整理的轮数（0 = 未知）。"""
    detail: str = ""
    """补充说明（失败原因 / 提取条数）。"""
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class ToolCallEvent:
    type: Literal["tool_call"] = field(default="tool_call", init=False)
    tool_use_id: str
    name: str
    arguments: dict[str, Any]
    annotations: Any = None  # 工具注解（read_only 等），供审批 policy
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class ToolResultEvent:
    type: Literal["tool_result"] = field(default="tool_result", init=False)
    result: Any
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class TurnEndEvent:
    """外层 turn 收尾；stop_reason 包含模型原因或 blocked/max_steps/no_response。"""

    type: Literal["turn_end"] = field(default="turn_end", init=False)
    stop_reason: str
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class AgentBeforeSettleEvent:
    type: Literal["agent_before_settle"] = field(default="agent_before_settle", init=False)
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class HandoffEvent:
    """控制权转移（agent A → agent B）。

    订阅者可用来做审计（谁转给了谁）、或按目标 agent 过滤 trace。
    `task` 是转交说明，不是用户原始输入。
    """

    type: Literal["handoff"] = field(default="handoff", init=False)
    from_agent: str = ""
    to_agent: str = ""
    task: str = ""
    session_id: str = ""

    @classmethod
    def from_request(cls, request: Any) -> HandoffEvent:
        """从唯一真相（`HandoffRequest`）派生，避免字段漂移。"""
        return cls(
            from_agent=request.from_agent,
            to_agent=request.to_agent,
            task=request.task,
        )


@dataclass(frozen=True, slots=True)
class BeforeCompactEvent:
    type: Literal["session_before_compact"] = field(default="session_before_compact", init=False)
    messages: tuple[Any, ...]
    tokens_before: int
    reason: str
    timestamp: float = field(default_factory=time.time)
    #: 哪个 run 发的。**由 `EventBus.dispatch` 自动注入**（调用方不用传），
    #: 用于让 recorder 把并行的子 run（`as_tool`）分开 —— 否则它们的
    #: `turn_start` / `tool_*` 全归到主 run，层级和归属都是错的。
    session_id: str = ""


# ---- Event 门面（事件名常量 + 工厂方法）----


class Event:
    """事件门面：事件名常量（on 订阅用）+ 工厂方法（dispatch 构造用）。"""

    AGENT_START = "agent_start"
    TURN_START = "turn_start"
    TURN_STEERING = "turn_steering"
    PROVIDER_STREAM_EVENT = "provider_stream_event"
    MESSAGE_START = "message_start"
    TOOL_EXECUTION_START = "tool_execution_start"
    TOOL_EXECUTION_END = "tool_execution_end"
    AGENT_END = "agent_end"
    SESSION_AFTER_COMPACT = "session_after_compact"
    SESSION_COMPACT_FAILED = "session_compact_failed"
    RETRIEVE_STARTED = "retrieve_started"
    RETRIEVE_COMPLETED = "retrieve_completed"

    INPUT = "input"
    SESSION_BEFORE_COMPACT = "session_before_compact"
    BEFORE_AGENT_START = "before_agent_start"
    CONTEXT = "context"
    BEFORE_PROVIDER_REQUEST = "before_provider_request"
    MESSAGE_END = "message_end"
    MODEL_CALL = "model_call"
    GUARDRAIL_TRIGGERED = "guardrail_triggered"
    """护栏触发（纯通知，不参与决策）。"""
    MEMORY_MAINTENANCE = "memory_maintenance"
    """记忆整理开始/结束（纯通知）。

    `turn_end` 之后跑，可能要几十秒（要调 LLM 抽取事实）。**必须在正文
    出来后通知一次**，否则界面只能干等 —— 用户看到的是「生成中」但模型
    早就不说话了。"""
    SPAN_START = "span_start"
    SPAN_END = "span_end"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    TURN_END = "turn_end"
    AGENT_BEFORE_SETTLE = "agent_before_settle"
    HANDOFF = "handoff"

    # notify 型工厂
    @classmethod
    def agent_start(cls, system_prompt: str = "", task: str = "") -> AgentStartEvent:
        return AgentStartEvent(system_prompt=system_prompt, task=task)

    @classmethod
    def turn_start(cls, turn: int, input: str = "", agent: str = "") -> TurnStartEvent:
        return TurnStartEvent(turn=turn, input=input, agent=agent)

    @classmethod
    def turn_steering(cls, text: str, turn: int) -> TurnSteeringEvent:
        return TurnSteeringEvent(text=text, turn=turn)

    @classmethod
    def provider_stream(cls, kind: str, data: Any) -> ProviderStreamEvent:
        return ProviderStreamEvent(kind=kind, data=data)

    @classmethod
    def message_start(cls, role: str) -> MessageStartEvent:
        return MessageStartEvent(role=role)

    @classmethod
    def tool_execution_start(
        cls, tool_use_id: str, name: str, arguments: dict[str, Any]
    ) -> ToolExecutionStartEvent:
        return ToolExecutionStartEvent(tool_use_id=tool_use_id, name=name, arguments=arguments)

    @classmethod
    def tool_execution_end(
        cls, tool_use_id: str, is_error: bool, name: str = "", result_preview: str = ""
    ) -> ToolExecutionEndEvent:
        return ToolExecutionEndEvent(
            tool_use_id=tool_use_id,
            is_error=is_error,
            name=name,
            result_preview=result_preview,
        )

    @classmethod
    def agent_end(
        cls, stop_reason: str = "", output: str = "", session_id: str = ""
    ) -> AgentEndEvent:
        return AgentEndEvent(stop_reason=stop_reason, output=output, session_id=session_id)

    @classmethod
    def after_compact(
        cls, tokens_before: int, tokens_after: int, summary: str
    ) -> AfterCompactEvent:
        return AfterCompactEvent(
            tokens_before=tokens_before, tokens_after=tokens_after, summary=summary
        )

    @classmethod
    def compact_failed(cls, reason: str, error_message: str | None = None) -> CompactFailedEvent:
        return CompactFailedEvent(reason=reason, error_message=error_message)

    @classmethod
    def retrieve_started(
        cls,
        query_hash: str,
        source: str = "memory",
        filters: tuple[str, ...] = (),
        corpus_version: str | None = None,
        query: str = "",
    ) -> RetrieveStartedEvent:
        return RetrieveStartedEvent(
            source=source,
            query_hash=query_hash,
            query=query,
            filters=filters,
            corpus_version=corpus_version,
        )

    @classmethod
    def retrieve_completed(
        cls,
        status: str,
        result_ids: tuple[str, ...],
        scores: tuple[float, ...],
        latency: float,
        result_count: int,
        source: str = "memory",
        scopes: tuple[str, ...] = (),
        query_hash: str = "",
        documents: tuple[str, ...] = (),
        hits: tuple[RetrievedHit, ...] = (),
    ) -> RetrieveCompletedEvent:
        return RetrieveCompletedEvent(
            source=source,
            query_hash=query_hash,
            status=status,
            result_ids=result_ids,
            scores=scores,
            latency=latency,
            result_count=result_count,
            scopes=scopes,
            documents=documents,
            hits=hits,
        )

    # actionable 型工厂
    @classmethod
    def handoff(cls, from_agent: str, to_agent: str, task: str) -> HandoffEvent:
        return HandoffEvent(from_agent=from_agent, to_agent=to_agent, task=task)

    @classmethod
    def input(cls, text: str) -> InputEvent:
        return InputEvent(text=text)

    @classmethod
    def before_agent_start(
        cls, system_prompt: str, tools: tuple[Any, ...]
    ) -> BeforeAgentStartEvent:
        return BeforeAgentStartEvent(system_prompt=system_prompt, tools=tools)

    @classmethod
    def context(cls, messages: tuple[Any, ...]) -> ContextEvent:
        return ContextEvent(messages=messages)

    @classmethod
    def before_provider_request(
        cls, messages: tuple[Any, ...], tools: tuple[Any, ...]
    ) -> BeforeProviderRequestEvent:
        return BeforeProviderRequestEvent(messages=messages, tools=tools)

    @classmethod
    def message_end(
        cls, message: Any, ttft_ms: float | None = None, ttfr_ms: float | None = None
    ) -> MessageEndEvent:
        return MessageEndEvent(message=message, ttft_ms=ttft_ms, ttfr_ms=ttfr_ms)

    @classmethod
    def guardrail_triggered(
        cls,
        *,
        validator: str,
        on: str,
        action: str,
        reason: str = "",
        changed: bool = False,
        instance_id: str = "",
        text: str = "",
        input: str = "",
    ) -> GuardrailTriggeredEvent:
        return GuardrailTriggeredEvent(
            validator=validator,
            on=on,
            action=action,
            reason=reason,
            changed=changed,
            instance_id=instance_id,
            text=text,
            input=input,
        )

    @classmethod
    def span_start(
        cls,
        span_id: str,
        name: str,
        parent_id: str | None = None,
        kind: str = "custom",
        **attrs: Any,
    ) -> SpanStartEvent:
        return SpanStartEvent(
            span_id=span_id, name=name, kind=kind, parent_id=parent_id, attrs=attrs
        )

    @classmethod
    def span_end(
        cls, span_id: str, is_error: bool = False, attrs: dict[str, Any] | None = None
    ) -> SpanEndEvent:
        return SpanEndEvent(span_id=span_id, is_error=is_error, attrs=attrs or {})

    @classmethod
    def model_call(cls, record: Any) -> ModelCallEvent:
        return ModelCallEvent(
            kind=record.kind,
            input=getattr(record, "input", "") or "",
            output=getattr(record, "output", "") or "",
            reasoning=getattr(record, "reasoning", "") or "",
            provider=record.provider,
            model=record.model,
            usage=record.usage,
            latency_ms=record.latency_ms,
        )

    @classmethod
    def tool_call(
        cls, tool_use_id: str, name: str, arguments: dict[str, Any], annotations: Any = None
    ) -> ToolCallEvent:
        return ToolCallEvent(
            tool_use_id=tool_use_id, name=name, arguments=arguments, annotations=annotations
        )

    @classmethod
    def tool_result(cls, result: Any) -> ToolResultEvent:
        return ToolResultEvent(result=result)

    @classmethod
    def turn_end(cls, stop_reason: str) -> TurnEndEvent:
        return TurnEndEvent(stop_reason=stop_reason)

    @classmethod
    def agent_before_settle(cls) -> AgentBeforeSettleEvent:
        return AgentBeforeSettleEvent()

    @classmethod
    def before_compact(
        cls, messages: tuple[Any, ...], tokens_before: int, reason: str
    ) -> BeforeCompactEvent:
        return BeforeCompactEvent(messages=messages, tokens_before=tokens_before, reason=reason)


# ---- EventBus ----

# 事件 sink：只记录关键事件（排除 provider_stream_event 等高频事件）
_LOG_EVENTS: frozenset[str] = frozenset(
    {
        "agent_start",
        "turn_start",
        "turn_end",
        "agent_end",
        "tool_execution_start",
        "tool_execution_end",
        "message_end",
        "model_call",
        "retrieve_completed",
        "session_after_compact",
        "session_compact_failed",
    }
)
_log = get_logger("hooks")


def _event_fields(event: Any) -> dict[str, Any]:
    """事件字段 → 日志字段：去掉 type/timestamp，消息体只记摘要，字符串递归脱敏。"""
    fields: dict[str, Any] = {}
    for key, value in dataclasses.asdict(event).items():
        # `input` / `output` 是给 trace 页看的（可能含 prompt 全文），
        # **绝不进日志** —— 否则每次调用都往磁盘写一遍用户内容
        if key in ("type", "timestamp", "input", "output"):
            continue
        if key == "usage" and value is not None and not isinstance(value, dict):
            fields["usage"] = dataclasses.asdict(value)
            continue
        if key == "message" and isinstance(value, dict):
            content = value.get("content") or []
            fields["message"] = {
                "role": value.get("role"),
                "stop_reason": value.get("stop_reason"),
                "blocks": len(content),
                "usage": value.get("usage"),
            }
            continue
        fields[key] = _redact_value(value)
    return fields


def _redact_value(value: Any) -> Any:
    """递归脱敏：dict 按字段名遮蔽，str 走文本级正则。"""
    if isinstance(value, (dict, list, tuple)):
        return redact_mapping(value)
    if isinstance(value, str):
        return redact(value)
    return value


#: 当前正在跑的 run 的 session。**子 run（`as_tool`）会覆盖它，结束后恢复** ——
#: contextvar 是 task-local，所以 `asyncio.gather` 出来的并行子 run 各看各的。
_current_run_session: ContextVar[str] = ContextVar("current_run_session", default="")


@contextmanager
def bind_run_session(session_id: str) -> Generator[None, None, None]:
    """把当前 task 的「活动 run」标成这个 session。

    `EventBus.dispatch` 用它给事件自动补 `session_id` —— 否则每个
    `Event.turn_start(...)` / `tool_execution_start(...)` 的调用点都得手写一遍
    （20 多个工厂 + 几十个调用点，漏一个就丢 span）。
    """
    token = _current_run_session.set(session_id)
    try:
        yield
    finally:
        _current_run_session.reset(token)


class EventBus:
    """事件总线：on 订阅，dispatch 派发。"""

    def __init__(self, context: HookContext | None = None) -> None:
        self._handlers: dict[str, list[Any]] = {}
        ctx = context or HookContext()
        if ctx.trace_id is None:
            ctx = replace(ctx, trace_id=new_trace_id())
        self._context = ctx
        # 观测器（由 sec.observability.attach 装配；未挂载时为 None）
        self.metrics: Any = None  # MetricsRegistry
        self.tracing: Any = None  # TraceRecorder

    def set_context(self, context: HookContext) -> None:
        """运行期更新上下文（session/store 在 run 开始后才知道）。"""
        if context.trace_id is None and self._context.trace_id is not None:
            context = replace(context, trace_id=self._context.trace_id)
        self._context = context

    @property
    def context(self) -> HookContext:
        """当前运行时上下文（供日志绑定 trace_id 等）。"""
        return self._context

    @overload
    def on(self, event_name: str, handler: Any) -> Callable[[], None]: ...

    @overload
    def on(self, event_name: str, handler: None = None) -> Callable[..., Any]: ...

    def on(self, event_name: str, handler: Any | None = None) -> Any:
        """注册 handler。支持 @bus.on(Event.TOOL_CALL) 装饰器与直接注册。"""
        if handler is not None:
            self._handlers.setdefault(event_name, []).append(handler)
            return lambda: self._handlers.get(event_name, []).remove(handler)

        def register(h: Any) -> Any:
            self._handlers.setdefault(event_name, []).append(h)
            return h

        return register

    async def dispatch(self, event: Any) -> Any:
        """派发事件对象，聚合 handler 决策。handler 签名 (event, ctx)。

        返回语义：
        - `Block`：某 handler 拦截（短路）
        - 非 None 值：最后一个替换值（末位获胜）
        - `None`：放行
        """
        # **给没带 `session_id` 的事件自动补上**（绝大多数工厂方法不传它）。
        # `tracing` 按 session 分 run 状态，缺了就会全落进 `""` —— 实测丢掉
        # `tool` / `retrieve` / `guardrail`，`turn` 的层级也塌掉。
        if not getattr(event, "session_id", ""):
            active = _current_run_session.get()
            if active:
                event = replace(event, session_id=active)

        event_name = event.type
        if event_name == Event.AGENT_START:
            # **每次 run 换一个新的 trace_id**：bus 是 session 级常驻的，
            # 构造时生成一次就固定的话，同一会话的多轮 run 全用同一个 id →
            # trace 表按 id 做 PK，后一次覆盖前一次（实测：多轮对话只有一条）。
            self._context = replace(self._context, trace_id=new_trace_id())
            # **重绑日志上下文**：`runner` 在 `agent_start` 之前 bind 过一次，
            # 那时 `bus.context.trace_id` 还是上一个 run 的——as_tool 子 run 因此
            # 会共用父的 trace_id（实测两个子 run 日志里同 id）。这里用新 id 覆盖，
            # 让日志里的 trace_id 和 span 实际落库的一致。
            bind(trace_id=self._context.trace_id)
        if event_name in _LOG_EVENTS:
            _log.info(event_name, extra={"sec_fields": _event_fields(event)})
        handlers = self._handlers.get(event_name, [])
        result: Any = None
        for handler in handlers:
            # **一个观察者抛错不该掐掉后面的观察者**：`trace_store` / WS sink /
            # guardrails 全挂在同一个 bus 上，之前任何一个抛异常都会让后续 handler
            # 静默不执行（实测：trace 偶发收不到 `agent_end`）。
            try:
                r = handler(event, self._context)
                if inspect.isawaitable(r):
                    r = await r
            except Exception:  # noqa: BLE001 — 继续派发给下一个 handler
                _log.exception("event handler failed: %s", event_name)
                continue
            if isinstance(r, Block):
                return r
            if r is not None:
                result = r
        return result
