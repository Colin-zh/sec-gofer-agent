"""工具抽象定义。

定义工具规范（ToolSpec）、执行器（ToolExecutor）、工具注解（ToolAnnotations）
与工具绑定（Tool），支持本地函数、MCP 远程、子 agent 委派三种执行形态
（后两种 P3/P4 实现）。
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, get_args, get_origin, get_type_hints, overload

import jsonschema

from sec.messages.content import ToolResultContent
from sec.tools.executor import (
    IsolatedExecutor,
    LocalExecutor,
    ToolContext,
    ToolExecutor,
    current_tool_context,
)

__all__ = [
    "Tool",
    "ToolAnnotations",
    "ToolContext",
    "ToolExecutor",
    "ToolExposure",
    "ToolSpec",
    "IsolatedExecutor",
    "LocalExecutor",
    "current_tool_context",
    "tool",
]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """模型可见的工具规范（name / description / JSON Schema）。"""

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolAnnotations:
    """工具注解（MCP 标准 hint，供 loop / guardrails 决策）。"""

    read_only: bool = False  # 只读 → 可并行、免审批
    destructive: bool = True  # 破坏性 → 需审批
    idempotent: bool = False  # 幂等 → 可安全重试
    open_world: bool = True  # 触达外部 → 需谨慎


type ToolExposure = Literal["direct", "model_only", "codemode", "deferred", "hidden"]


@dataclass(frozen=True, slots=True)
class Tool:
    """工具：规范 + 执行器 + 注解 + 暴露方式。"""

    spec: ToolSpec
    executor: ToolExecutor
    annotations: ToolAnnotations = field(default_factory=ToolAnnotations)
    exposure: ToolExposure = "direct"
    isolated: bool = False  # 子进程执行（可硬停，见 sec.tools.isolated）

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
        isolated: bool = False,
        timeout: float | None = None,
    ) -> Tool:
        """从 Python 函数生成 schema + 执行器。

        `isolated=True` 时用 IsolatedExecutor（子进程，可 terminate 硬停）；
        `timeout` 仅对 isolated 生效（普通工具的超时由调用方 wait_for 控制）。
        """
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

        executor: Any
        if isolated:
            executor = IsolatedExecutor(function, timeout=timeout)
        else:
            executor = LocalExecutor(function)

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
            executor=executor,
            isolated=isolated,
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
    isolated: bool = False,
    timeout: float | None = None,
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
    isolated: bool = False,
    timeout: float | None = None,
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
    isolated: bool = False,
    timeout: float | None = None,
) -> Tool | Callable[[Callable[..., Any]], Tool]:
    """将 Python 函数封装为工具（装饰器，支持带/不带参数）。

    参数分组（详见 docs/notes/SecGoferAgent/tools/tool.md）：

    标识:
        name: 工具名（默认函数名，需匹配 ^[a-zA-Z0-9_-]{1,64}$）。
        description: 模型理解用途的唯一依据（默认为 docstring）。

    注解（写进 ToolAnnotations，影响并行/审批/重试）:
        read_only: 只读 → 可并行执行 + 免审批。默认 False（保守）。
        destructive: 破坏性 → 需人工审批。默认 True。
        idempotent: 幂等 → 可安全重试。默认 False。
        open_world: 触达外部（网络/第三方）。默认 True。

    执行:
        exposure: 暴露方式（direct/model_only/codemode/deferred/hidden）。
        isolated: 子进程执行 → 可 terminate 硬停、崩溃隔离。
            代价：函数必须模块级（可 pickle）、参数/返回值可 pickle、
            额外丢失：闭包（不可 pickle）、全局状态/连接池（独立进程）。
            注意 `ToolContext.session` 在两种执行器下都是 None（预留字段）。
        timeout: 执行超时（秒），仅对 isolated 生效。

    工具内部可用（不是参数，走 contextvar 自动注入）:
        span(name, **attrs): 打点；同步函数用 `with`，async 用 `async with`。
        current_tool_context(): 取 cancel / progress。
    """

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
            isolated=isolated,
            timeout=timeout,
        )

    if function is not None:
        return decorate(function)
    return decorate
