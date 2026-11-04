"""工具抽象定义。

定义工具规范（ToolSpec）、执行器（ToolExecutor）、工具注解（ToolAnnotations）
与工具绑定（Tool），支持本地函数、MCP 远程、子 agent 委派三种执行形态
（后两种 P3/P4 实现）。
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import inspect
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Protocol, get_args, get_origin, get_type_hints, overload

import jsonschema

from sec.messages.content import ToolResultContent


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """模型可见的工具规范（name / description / JSON Schema）。"""

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolContext:
    """执行器运行时上下文（最小必要注入）。"""

    session: Any = None
    progress: Any = None  # ProgressSink（P1 未实现）
    cancel: Any = None  # CancelSignal（P1 未实现）
    tool_use_id: str | None = None


@dataclass(frozen=True, slots=True)
class ToolAnnotations:
    """工具注解（MCP 标准 hint，供 loop / guardrails 决策）。"""

    read_only: bool = False  # 只读 → 可并行、免审批
    destructive: bool = True  # 破坏性 → 需审批
    idempotent: bool = False  # 幂等 → 可安全重试
    open_world: bool = True  # 触达外部 → 需谨慎


type ToolExposure = Literal["direct", "model_only", "codemode", "deferred", "hidden"]


class ToolExecutor(Protocol):
    """工具执行器协议：统一入口。"""

    async def run(
        self,
        arguments: dict[str, Any],
        context: ToolContext,
    ) -> ToolResultContent: ...


@dataclass(frozen=True, slots=True)
class Tool:
    """工具：规范 + 执行器 + 注解 + 暴露方式。"""

    spec: ToolSpec
    executor: ToolExecutor
    annotations: ToolAnnotations = field(default_factory=ToolAnnotations)
    exposure: ToolExposure = "direct"

    async def run(
        self,
        arguments: dict[str, Any],
        context: ToolContext,
    ) -> ToolResultContent:
        """校验参数后委托执行器，返回工具结果消息块。"""
        _validate_arguments(arguments, self.spec.parameters)
        return await self.executor.run(arguments, context)

    @classmethod
    def from_callable(
        cls,
        function: Callable[..., Any],
        *,
        name: str | None = None,
        description: str | None = None,
        read_only: bool = False,
        destructive: bool = True,
        idempotent: bool = False,
        open_world: bool = True,
        exposure: ToolExposure = "direct",
    ) -> Tool:
        """从 Python 函数生成 schema + LocalExecutor。"""
        signature = inspect.signature(function)
        type_hints = get_type_hints(function)
        properties: dict[str, Any] = {}
        required: list[str] = []
        for param_name, param in signature.parameters.items():
            if param.kind in (
                inspect.Parameter.VAR_POSITIONAL,
                inspect.Parameter.VAR_KEYWORD,
            ):
                raise TypeError("tool functions cannot use *args or **kwargs")
            annotation = type_hints.get(param_name, param.annotation)
            properties[param_name] = _schema_for(annotation)
            if param.default is inspect.Parameter.empty:
                required.append(param_name)

        tool_name = (name or function.__name__).strip()
        if not tool_name:
            raise ValueError("tool name must not be empty")
        spec = ToolSpec(
            name=tool_name,
            description=description or inspect.getdoc(function) or "",
            parameters={
                "type": "object",
                "properties": properties,
                "required": required,
            },
        )
        return cls(
            spec=spec,
            executor=LocalExecutor(function),
            annotations=ToolAnnotations(
                read_only=read_only,
                destructive=destructive,
                idempotent=idempotent,
                open_world=open_world,
            ),
            exposure=exposure,
        )

    @classmethod
    def from_mcp(
        cls,
        *,
        name: str,
        description: str,
        parameters: dict[str, Any],
        connection: Any,
        read_only: bool = False,
        destructive: bool = True,
        idempotent: bool = False,
        open_world: bool = True,
        exposure: ToolExposure = "direct",
    ) -> Tool:
        """从 MCP 工具现成 schema 绑定（P4 实现 McpExecutor）。"""
        raise NotImplementedError("from_mcp is not implemented yet (P4)")

    @classmethod
    def from_subagent(
        cls,
        *,
        name: str,
        description: str,
        agent: Any,
        read_only: bool = False,
        destructive: bool = True,
        idempotent: bool = False,
        open_world: bool = True,
        exposure: ToolExposure = "direct",
    ) -> Tool:
        """从子 agent 绑定（P3 实现 SubagentExecutor）。"""
        raise NotImplementedError("from_subagent is not implemented yet (P3)")


class LocalExecutor:
    """本地函数执行器（同步函数跑线程，异步函数直接 await）。"""

    def __init__(self, function: Callable[..., Any]) -> None:
        self._function = function

    async def run(
        self,
        arguments: dict[str, Any],
        context: ToolContext,
    ) -> ToolResultContent:
        try:
            if inspect.iscoroutinefunction(self._function):
                result = await self._function(**arguments)
            else:
                # 传播 contextvar（当前 bus 等）到线程池，同步工具内 span() 才可用
                ctx = contextvars.copy_context()
                result = await asyncio.to_thread(
                    ctx.run, functools.partial(self._function, **arguments)
                )
        except Exception as exc:
            return ToolResultContent(
                tool_use_id=context.tool_use_id or "",
                content=str(exc),
                is_error=True,
            )
        return _pack_result(result, context.tool_use_id or "")


def _pack_result(result: Any, tool_use_id: str) -> ToolResultContent:
    """把函数返回值包装为 ToolResultContent。"""
    if isinstance(result, ToolResultContent):
        if result.tool_use_id:
            return result
        return replace(result, tool_use_id=tool_use_id)
    return ToolResultContent(
        tool_use_id=tool_use_id,
        content=str(result),
        is_error=False,
    )


def _schema_for(annotation: Any) -> dict[str, Any]:
    """从类型注解生成 JSON Schema 片段。"""
    if annotation is inspect.Signature.empty or annotation is Any:
        return {}
    base = {
        str: {"type": "string"},
        int: {"type": "integer"},
        float: {"type": "number"},
        bool: {"type": "boolean"},
        dict: {"type": "object"},
        list: {"type": "array"},
        type(None): {"type": "null"},
    }
    if annotation in base:
        return base[annotation]
    origin = get_origin(annotation)
    args = get_args(annotation)
    if origin is list:
        item_schema = _schema_for(args[0]) if args else {}
        return {"type": "array", "items": item_schema}
    if origin is dict:
        return {"type": "object"}
    raise TypeError(
        f"unsupported tool parameter annotation: {annotation!r}; "
        "use Tool.from_mcp with an explicit schema for complex types"
    )


def _validate_arguments(arguments: dict[str, Any], schema: dict[str, Any]) -> None:
    """用 JSON Schema 校验参数。"""
    jsonschema.validate(arguments, schema)


@overload
def tool(
    function: Callable[..., Any],
    *,
    name: str | None = None,
    description: str | None = None,
    read_only: bool = False,
    destructive: bool = True,
    idempotent: bool = False,
    open_world: bool = True,
    exposure: ToolExposure = "direct",
) -> Tool: ...


@overload
def tool(
    function: None = None,
    *,
    name: str | None = None,
    description: str | None = None,
    read_only: bool = False,
    destructive: bool = True,
    idempotent: bool = False,
    open_world: bool = True,
    exposure: ToolExposure = "direct",
) -> Callable[[Callable[..., Any]], Tool]: ...


def tool(
    function: Callable[..., Any] | None = None,
    *,
    name: str | None = None,
    description: str | None = None,
    read_only: bool = False,
    destructive: bool = True,
    idempotent: bool = False,
    open_world: bool = True,
    exposure: ToolExposure = "direct",
) -> Tool | Callable[[Callable[..., Any]], Tool]:
    """将 Python 函数封装为工具（装饰器，支持带/不带参数）。"""

    def decorate(target: Callable[..., Any]) -> Tool:
        return Tool.from_callable(
            target,
            name=name,
            description=description,
            read_only=read_only,
            destructive=destructive,
            idempotent=idempotent,
            open_world=open_world,
            exposure=exposure,
        )

    if function is not None:
        return decorate(function)
    return decorate
