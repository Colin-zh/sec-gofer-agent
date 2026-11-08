---
tags: [tools, design, mcp]
所属模块: src/sec/tools/mcp/bridge.py
---

# MCP 桥接

> 对应源码：`src/sec/tools/mcp/bridge.py`（占位，未实现）。

## 职责（先看这个）

把 MCP 工具描述转换成 `sec.tools.Tool`，使 [[loop]] 无需感知 MCP 协议。

## 映射规则

| MCP | sec.tools |
| --- | --- |
| `name` | `ToolSpec.name`（必要时加前缀避免冲突） |
| `description` | `ToolSpec.description` |
| `inputSchema` | `ToolSpec.parameters`（JSON Schema 直接复用） |
| `annotations.readOnlyHint` | `ToolAnnotations.read_only` |
| `annotations.destructiveHint` | `ToolAnnotations.destructive` |
| 调用 | `executor` 转发到 [[client]] |

## 关键决策

| 决策 | 选择 | 理由 |
| --- | --- | --- |
| 是否包装成 `Tool.from_callable` | ❌ | MCP 已有 schema，不需要从函数签名推断 |
| 命名冲突 | 加 server 前缀（`server__tool`） | 多个 MCP server 可能重名 |
| 注解透传 | ✅ 仅映射已知 hint，缺省保守 | 让 [[护栏总览]] 识别只读提示；hint 不是授权或安全边界 |

## 目标接口与代码映射（未实现）

当前 `src/sec/tools/mcp/bridge.py` 只有模块说明；`Tool.from_mcp()` 也仍抛出 `NotImplementedError`。下面是目标合同示意，不是当前可运行 API。Bridge 将一个连接目录快照转换为本地 `Tool` 对象，绑定该快照 revision 与远端 tool 名；它不拥有 MCP session，也不负责重连策略。

```python
from collections.abc import Sequence
from dataclasses import dataclass

from sec.messages.content import ToolResultContent
from sec.tools.executor import ToolContext
from sec.tools.mcp.client import McpCallResult, McpClient, McpToolDescriptor
from sec.tools.tool import Tool, ToolAnnotations, ToolExecutor, ToolSpec


@dataclass(frozen=True)
class McpToolExecutor(ToolExecutor):
    client: McpClient
    remote_name: str
    catalog_revision: str
    timeout: float = 60.0

    async def run(
        self, arguments: dict[str, object], context: ToolContext
    ) -> ToolResultContent:
        if context.tool_use_id is None:
            raise RuntimeError("MCP tool execution requires tool_use_id")
        result = await self.client.call(
            self.remote_name,
            arguments,
            catalog_revision=self.catalog_revision,
            timeout=self.timeout,
        )
        return ToolResultContent(
            tool_use_id=context.tool_use_id,
            content=result.text,
            is_error=result.is_error,
        )


def bridge_tools(
    client: McpClient,
    server_alias: str,
    revision: str,
    descriptors: Sequence[McpToolDescriptor],
) -> tuple[Tool, ...]:
    bridged: list[Tool] = []
    seen: set[str] = set()
    for descriptor in descriptors:
        public_name = f"{server_alias}__{descriptor.name}"
        if public_name in seen:
            raise ValueError(f"duplicate bridged tool name: {public_name}")
        seen.add(public_name)
        hints = descriptor.annotations
        bridged.append(
            Tool(
                spec=ToolSpec(
                    name=public_name,
                    description=descriptor.description,
                    parameters=descriptor.input_schema,
                ),
                executor=McpToolExecutor(
                    client=client,
                    remote_name=descriptor.name,
                    catalog_revision=revision,
                ),
                annotations=ToolAnnotations(
                    read_only=hints.get("readOnlyHint", False),
                    destructive=hints.get("destructiveHint", True),
                    idempotent=hints.get("idempotentHint", False),
                    open_world=True,
                ),
            )
        )
    return tuple(bridged)
```

`McpToolDescriptor`, `McpCallResult`, and `McpClient` are owned by [[client]] and imported rather than redefined here. `bridge_tools()` copies the server-provided JSON Schema into `ToolSpec.parameters`; the existing `Tool.run()` boundary remains responsible for validating model arguments before invoking the executor. The executor maps the local public name back to the exact remote name and pins calls to the directory revision used to build the tool. A changed catalog is rejected by the client before dispatch, so callers must refresh/rebuild the tool list rather than silently invoking a changed schema. The snippet uses a normalized `McpCallResult.text`; the protocol adapter must convert MCP content blocks deliberately (including structured content) and must not drop remote `isError`.

Unknown/missing hints use conservative defaults; hints can inform guardrail review but must never grant authorization, skip policy checks, or prove an operation safe to retry. Prefixes must be stable and validated; collisions or invalid local tool names are explicit construction errors, not last-write-wins. Schema validation failures are local pre-dispatch errors. Remote tool errors are returned as `ToolResultContent(is_error=True)`; protocol/version errors, transport loss, timeout, and unknown outcome remain explicit failures from the client/runtime, not success-shaped tool results.

The Bridge depends on the stable `McpClient` contract and the existing `Tool`, `ToolSpec`, `ToolAnnotations`, `ToolExecutor`, and `ToolResultContent` interfaces. It has no separate connection lifecycle or persistence. Reconnect may change server tool definitions: invalidate/rebuild all bridged tools on revision drift. A response lost after dispatch is outcome-unknown; neither Bridge nor client may blindly retry a side-effecting call. A timeout/cancellation does not prove that the server stopped.

建议验证：完整字段映射与缺省注解、schema 校验在 dispatch 前失败、server 前缀和重名、每个 executor 保留 remote name 与 catalog revision、目录漂移拒绝旧工具、远端 tool error 正确标记、结构化响应转换、缺少 `tool_use_id`、dispatch 后断连不自动重放且错误状态可见、重连后旧 Bridge 工具失效并可重建。

## 相关

- [[mcp总览]]（MOC）
- [[client]]
- [[tool]]（Tool / ToolAnnotations）
