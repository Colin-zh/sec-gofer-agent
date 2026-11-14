"""FastAPI 依赖注入：所有单例都挂在 `app.state` 上，这里只做取值。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any
from urllib.parse import unquote

from fastapi import Depends, Header, Request

from sec import SessionStore
from sec.llm.base import ModelProvider
from sec.storage.session_store import SessionStore as _Store

if TYPE_CHECKING:
    from sec_server.config import ServerSettings
    from sec_server.runs import RunManager


async def get_settings(request: Request) -> ServerSettings:
    return request.app.state.settings


async def get_store(request: Request) -> SessionStore:
    return request.app.state.store


async def get_provider(request: Request) -> ModelProvider | None:
    """测试注入假 provider；生产为 None（`Agent.run` 自己按 settings 建）。"""
    return getattr(request.app.state, "provider", None)


async def get_runs(request: Request) -> RunManager:
    return request.app.state.runs


async def get_rules(request: Request):  # noqa: ANN202
    return request.app.state.approval_rules


async def get_agents(request: Request):  # noqa: ANN202
    """harness 目录的注册表（`AgentRegistry`，可 `reload()`）。"""
    return request.app.state.agents


async def get_guardrails(request: Request):  # noqa: ANN202
    """护栏配置（`GuardrailStore`，内存索引 + 落库）。"""
    return request.app.state.guardrails


async def get_trace_store(request: Request):  # noqa: ANN202
    """trace 落库（server 自建，见 `trace_store.py`）。"""
    return getattr(request.app.state, "trace_store", None)


async def get_mcp(request: Request):  # noqa: ANN202
    """已连接的 MCP server 池（`McpManager`）。"""
    return request.app.state.mcp


async def get_procedural(request: Request):  # noqa: ANN202
    """程序记忆（每用户一套 `ProceduralStore`）。"""
    return getattr(request.app.state, "procedural", None)


async def get_cognition(request: Request):  # noqa: ANN202
    """共享的 `Cognition`（记忆 / 知识库）；没配 embedding 时为 None。"""
    return getattr(request.app.state, "cognition", None)


async def current_user(x_sec_user: Annotated[str | None, Header()] = None) -> str:
    """身份从反代注入的 `X-Sec-User` 取；缺省 `local`。

    **不做登录**：那是平台；本服务假设「前面有反代做认证」或「本地单用户」。

    **`unquote`**：浏览器 `fetch` 的 header 只能是 ISO-8859-1，非 ASCII 的
    user id（如中文名）会让 `fetch` 直接抛 `TypeError`（实测）。前端对
    `X-Sec-User` 做 `encodeURIComponent`，这里 `unquote` 还原 —— 和 WS 的
    `?user=`（URLSearchParams 自动编码 + FastAPI 自动解码）保持一致。
    """
    return unquote((x_sec_user or "local").strip() or "local")


SettingsDep = Annotated["ServerSettings", Depends(get_settings)]
StoreDep = Annotated[_Store, Depends(get_store)]
ProviderDep = Annotated[Any, Depends(get_provider)]
RunsDep = Annotated["RunManager", Depends(get_runs)]
RulesDep = Annotated[Any, Depends(get_rules)]
AgentsDep = Annotated[Any, Depends(get_agents)]
GuardrailsDep = Annotated[Any, Depends(get_guardrails)]
TraceStoreDep = Annotated[Any, Depends(get_trace_store)]
McpDep = Annotated[Any, Depends(get_mcp)]
CognitionDep = Annotated[Any, Depends(get_cognition)]
ProceduralDep = Annotated[Any, Depends(get_procedural)]
UserDep = Annotated[str, Depends(current_user)]
