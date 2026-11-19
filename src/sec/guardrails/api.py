"""Guardrails 门面（用户 API）：配置层 + 路由 + 接入 loop。

用户唯一入口：`Guardrails.from_config()/from_preset()` + `register(bus)`。
`Guard` 门面（guard.py）降级为底层原语，用户不直接使用。
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from sec.guardrails.builtins import LLMValidator
from sec.guardrails.builtins.tool_call_approval import ToolCallApproval
from sec.guardrails.policy import ApprovalPolicy, ReadOnlyApprovalPolicy
from sec.guardrails.validator import OnFailAction, Validator
from sec.llm.base import ModelProvider
from sec.llm.calls import CallKind, call_kind
from sec.llm.judge import EvalModeName, SystemOneProvider, resolve_judge
from sec.messages.content import TextContent
from sec.messages.message import AssistantMessage, Message
from sec.prompt import Prompt
from sec.runtime.hooks import Block, Event, EventBus

if TYPE_CHECKING:
    from sec.config.settings import Settings


class SuggestAlternativePrompt(Prompt):
    """护栏替代参数建议提示词（自由 JSON 输出：替代参数 dict 或 null）。"""

    instruction = (
        "你是安全助手。给定一个被安全策略拦截的危险工具调用，"
        "请建议一个更安全的替代参数，只返回 JSON 对象（替代参数），"
        "无法替代则返回 null，不要解释。\n\n"
        "工具：{tool}\n参数：{args}"
    )
    examples = ()


@dataclass(frozen=True, slots=True)
class ValidatorConfig:
    """单个 validator 的声明式配置（用户接口）。"""

    validator: str  # 类名，如 "ContainsString"
    on: tuple[str, ...] | None = None  # 覆盖类默认挂载点
    on_fail: OnFailAction | None = None  # 覆盖类默认失败动作
    params: dict[str, Any] = field(default_factory=dict)  # 外部参数（substring/min/max/...）
    instance_id: str = ""
    """实例标识（`BanList@2`）。**只用于遥测**：同一个 validator 配多次时，
    `guardrail_triggered` 事件靠它区分是哪一个实例触发的。"""


# 内置配置模板（preset）：命名的配置列表，用户套用 + overrides 覆盖
PRESETS: dict[str, list[dict]] = {
    "input_safety": [
        {"validator": "PromptInjectionDetector", "on": ["input", "before_provider_request"]},
        {"validator": "DetectJailbreak", "on": ["input", "before_provider_request"]},
        {"validator": "DetectPII", "on": ["input", "message_end", "tool_result"]},
        {"validator": "BanList", "params": {"banned_words": []}},
    ],
    "output_json": [
        {"validator": "ValidJSON"},
        {"validator": "ValidLength", "params": {"max": 1000}},
    ],
    "sql_guard": [
        {"validator": "ValidSQL"},
        {"validator": "ExcludeSQLPredicates"},
    ],
    "chat_output": [
        {"validator": "ToxicLanguageLLM"},
        {"validator": "PolitenessCheck"},
    ],
}


def _lookup(name: str) -> type[Validator]:
    """类名 → 内置 validator 类。"""
    import sec.guardrails.builtins as builtins

    cls = getattr(builtins, name, None)
    if cls is None or not isinstance(cls, type) or not issubclass(cls, Validator):
        raise ValueError(f"unknown validator: {name!r}")
    return cls


def _fix_message_text(message: AssistantMessage, fixed: str) -> AssistantMessage:
    """替换助手消息里的首个 TextContent 文本（fix 遮蔽）。"""
    replaced = False
    blocks: list[Any] = []
    for block in message.content:
        if isinstance(block, TextContent) and not replaced:
            blocks.append(TextContent(text=fixed))
            replaced = True
        else:
            blocks.append(block)
    return replace(message, content=tuple(blocks))


def _result_text(result: Any) -> str:
    return getattr(result, "content", "") or str(result)


def _messages_text(messages: Sequence[Any]) -> str:
    return "\n".join(getattr(m, "text", "") for m in messages)


def _apply_overrides(merged: list[dict], overrides: dict[str, Any]) -> list[dict]:
    """按 "preset.validator.param" 路径覆盖 merged 里的 params。"""
    for item in merged:
        name = item["validator"]
        params = item.setdefault("params", {})
        for path, value in overrides.items():
            parts = path.split(".")
            if len(parts) >= 2 and parts[-2] == name:
                params[parts[-1]] = value
    return merged


class Guardrails:
    """护栏门面（用户 API）。

    配置层：`from_config(map)` / `from_preset(模板)`，provider 统一注入 LLM 式。
    运行时：`register(bus)` 按 validator.on 路由到对应事件的 handler。
    """

    def __init__(
        self,
        llm_provider: ModelProvider | None = None,
        policy: ApprovalPolicy | None = None,
        suggest_alternatives: bool = False,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
    ):
        self.provider = llm_provider
        # 懒解析：没给 llm_provider/settings 就先不造（`from_preset` 里多数护栏不用 LLM 判定）
        self.judge = (
            resolve_judge(
                settings,
                llm_provider,
                system_one_provider=system_one_provider,
                eval_mode=eval_mode,
                kind=CallKind.GUARDRAILS_VALIDATE,
            )
            if llm_provider is not None or settings is not None or system_one_provider is not None
            else None
        )
        self.suggest_alternatives = suggest_alternatives  # 挂起时自动生成安全替代建议
        self._policy = policy or ReadOnlyApprovalPolicy()
        self._validators: list[tuple[Validator, OnFailAction | None, dict]] = []
        #: 注册时捕获（`_dispatch` 要发 `guardrail_triggered` 事件，见 `register`）
        self._bus: EventBus | None = None
        #: `id(validator) → instance_id`（遥测用，见 `ValidatorConfig.instance_id`）
        self._instance_ids: dict[int, str] = {}
        if not self._validators_for(Event.TOOL_CALL):
            self.use(ToolCallApproval(self._policy))

    def rebuild(self, config: Sequence[ValidatorConfig | dict]) -> None:
        """**就地**换配置，不动已注册的 handler。

        bus 上注册的是 `self._dispatch`（绑定方法），所以改 `_validators` 内容就能
        让「下一个 run 生效」，不用卸载重挂 —— server 侧改护栏配置时靠这个热更新。
        会话级 bus 是常驻的（WS 连接时建的），不重建的话改完配置要等重连才生效。

        构造函数加的内置 validator（`ToolCallApproval`）会被保留。
        """
        builtin = [item for item in self._validators if isinstance(item[0], ToolCallApproval)]
        self._validators = builtin
        self._instance_ids.clear()
        for item in config:
            cfg = item if isinstance(item, ValidatorConfig) else ValidatorConfig(**item)
            self.use(
                cfg.validator,
                on=cfg.on,
                on_fail=cfg.on_fail,
                instance_id=cfg.instance_id,
                **cfg.params,
            )

    @classmethod
    def from_config(
        cls,
        config: Sequence[ValidatorConfig | dict],
        llm_provider: ModelProvider | None = None,
        policy: ApprovalPolicy | None = None,
        suggest_alternatives: bool = False,
        *,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
    ) -> Guardrails:
        """从配置 map 构建（唯一用户入口）。"""
        g = cls(
            llm_provider=llm_provider,
            policy=policy,
            suggest_alternatives=suggest_alternatives,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
        )
        for item in config:
            cfg = item if isinstance(item, ValidatorConfig) else ValidatorConfig(**item)
            g.use(
                cfg.validator,
                on=cfg.on,
                on_fail=cfg.on_fail,
                instance_id=cfg.instance_id,
                **cfg.params,
            )
        return g

    @classmethod
    def from_preset(
        cls,
        *presets: str,
        overrides: dict[str, Any] | None = None,
        llm_provider: ModelProvider | None = None,
        policy: ApprovalPolicy | None = None,
        suggest_alternatives: bool = False,
        system_one_provider: SystemOneProvider | None = None,
        eval_mode: EvalModeName | None = None,
        settings: Settings | None = None,
    ) -> Guardrails:
        """套用内置配置模板 + overrides 覆盖参数。"""
        merged: list[dict] = []
        for name in presets:
            if name not in PRESETS:
                raise ValueError(f"unknown preset: {name!r}; available: {sorted(PRESETS)}")
            merged.extend(PRESETS[name])
        if overrides:
            merged = _apply_overrides(merged, overrides)
        return cls.from_config(
            merged,
            llm_provider=llm_provider,
            policy=policy,
            suggest_alternatives=suggest_alternatives,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,
            settings=settings,
        )

    def use(
        self,
        validator: Validator | type[Validator] | str,
        on: tuple[str, ...] | None = None,
        on_fail: OnFailAction | None = None,
        instance_id: str = "",
        **config: Any,
    ) -> Guardrails:
        """底层添加；str 名查类，LLM 式注入 self.provider，on 实例级覆盖类默认。"""
        if isinstance(validator, str):
            validator = _lookup(validator)
        if isinstance(validator, type):
            validator = (
                validator(provider=self.provider, judge=self.judge)
                if issubclass(validator, LLMValidator)
                else validator()
            )
        if instance_id:
            self._instance_ids[id(validator)] = instance_id
        if on is not None:
            validator.on = tuple(on)
        self._validators.append((validator, on_fail, config))
        return self

    def register(self, bus: EventBus) -> EventBus:
        """按 on 路由：每个事件名挂一个 handler，内部跑 on 含该事件的 validator。

        捕获 `bus` 是为了**发护栏触发事件**（`guardrail_triggered`）——
        `_dispatch` 拿到的 `ctx` 里没有 bus，只能在注册时留一份。
        """
        self._bus = bus
        for event_name in self._event_names():
            bus.on(event_name, self._make_handler(event_name))
        return bus

    def _event_names(self) -> list[str]:
        names: list[str] = []
        for validator, _, _ in self._validators:
            for name in validator.on:
                if name not in names:
                    names.append(name)
        return names

    def _validators_for(self, event_name: str) -> list[tuple[Validator, OnFailAction | None, dict]]:
        return [(v, of, cfg) for v, of, cfg in self._validators if event_name in v.on]

    def _make_handler(self, event_name: str):
        async def handler(event: Any, ctx: Any) -> Any:
            return await self._dispatch(event_name, event, ctx)

        return handler

    async def _dispatch(self, event_name: str, event: Any, ctx: Any) -> Any:
        text, payload = self._extract(event_name, event)
        for validator, on_fail, cfg in self._validators_for(event_name):
            result = await validator.validate(text, **cfg, **payload)
            if result.passed:
                continue
            action = str(on_fail or result.on_fail)
            # **先发通知再执行**：`_apply_action` 可能返回 `Block` 短路整个 run，
            # 之后再发就来不及了。`guardrail_triggered` 不挂在任何 validator 的
            # `on` 上，不会递归。
            if self._bus is not None:
                await self._bus.dispatch(
                    Event.guardrail_triggered(
                        validator=type(validator).__name__,
                        on=event_name,
                        action=action,
                        reason=result.reason or "",
                        changed=bool(result.fixed is not None and result.fixed != text),
                        instance_id=self._instance_ids.get(id(validator), ""),
                        # 只对 `fix` 给文本：前端要就地替换用户那条气泡
                        text=str(result.fixed) if action == "fix" and result.fixed else "",
                        # 原文（截断）：trace 页要和 text 配对看「改了什么」
                        input=(text[:2000] if isinstance(text, str) else ""),
                    )
                )
            return await self._apply_action(event_name, event, action, result, ctx)
        return None

    def _extract(self, event_name: str, event: Any) -> tuple[str, dict]:
        if event_name == Event.INPUT:
            return event.text, {}
        if event_name == Event.MESSAGE_END:
            return event.message.text, {}
        if event_name == Event.TOOL_CALL:
            return event.name, {
                "arguments": event.arguments,
                "annotations": getattr(event, "annotations", None),
            }
        if event_name == Event.TOOL_RESULT:
            return _result_text(event.result), {}
        if event_name == Event.BEFORE_PROVIDER_REQUEST:
            return _messages_text(event.messages), {}
        return "", {}

    async def _apply_action(
        self, event_name: str, event: Any, action: str, result: Any, ctx: Any
    ) -> Any:
        if action == "reject":
            return Block(reason=result.reason)
        if action == "refrain":
            return Block(reason=result.reason, refrain=True)
        if action == "noop":
            return None
        if action == "fix":
            return self._fix_value(event_name, event, result)
        if action == "ask":
            return await self._suspend(event, result, ctx)
        return Block(reason=result.reason)

    def _fix_value(self, event_name: str, event: Any, result: Any) -> Any:
        fixed = result.fixed
        if fixed is None:
            return Block(reason=result.reason)
        if event_name == Event.INPUT:
            return replace(event, text=fixed)
        if event_name == Event.MESSAGE_END:
            return replace(event, message=_fix_message_text(event.message, fixed))
        # TOOL_CALL / TOOL_RESULT / BEFORE_PROVIDER_REQUEST 的 fix 替换后置
        return None

    async def _suspend(self, event: Any, result: Any, ctx: Any) -> Block:
        """ask 挂起：RUNNING → WAITING_INPUT + 审批队列落盘 + Block。"""
        from sec.session.state import PendingApproval, SessionStatus

        session = ctx.session
        store = ctx.store
        if session is None or store is None:
            return Block(reason=result.reason)
        suggestion = await self._suggest_alternative(event) if self.suggest_alternatives else None
        pending = PendingApproval(
            tool_use_id=event.tool_use_id,
            name=event.name,
            arguments=event.arguments,
            suggestion=suggestion,
        )
        session.pending_approval = tuple(session.pending_approval) + (pending,)
        # **幂等**：同一条 assistant 里多个工具都命中审批时，第二个再迁一次会抛
        # `ValueError: 非法迁移 waiting_input -> waiting_input`，把整个 handler 干挂
        # （实测：一场 run 里 2 个危险工具 → 审批事件处理器报错）。
        if session.status != SessionStatus.WAITING_INPUT:
            session.transition(SessionStatus.WAITING_INPUT)
        await store.set_pending_approval(session.id, session.pending_approval)
        await store.update_status(session.id, str(session.status))
        # 挂起：不写 tool_result（等 approve/deny），否则同一个 tool_use 会有两条结果
        return Block(reason=result.reason, suspended=True)

    async def _suggest_alternative(self, event: Any) -> dict[str, Any] | None:
        """调 provider 生成危险操作的安全替代参数（JSON dict），失败/无 provider 返回 None。"""
        if self.provider is None:
            return None
        prompt = SuggestAlternativePrompt().format(
            tool=event.name,
            args=json.dumps(event.arguments, ensure_ascii=False),
        )
        try:
            with call_kind(CallKind.GUARDRAILS_SUGGEST):
                reply = await self.provider.complete([Message.user(prompt)])
        except Exception:  # noqa: BLE001 - 建议失败不阻断挂起
            return None
        text = reply.text.strip()
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            match = re.search(r"\{.*\}", text, re.DOTALL)
            if match is None:
                return None
            try:
                data = json.loads(match.group())
            except json.JSONDecodeError:
                return None
        return data if isinstance(data, dict) else None
