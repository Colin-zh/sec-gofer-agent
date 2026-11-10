"""资源引用解析：`ResourceRef` → 可执行的 `Tool`。

**职责边界**：

| 层 | 做什么 |
| --- | --- |
| `agent.bindings` | 只描述「用哪个资源」（纯数据） |
| `runtime.resolver` | 把引用解析成实例（import / 查表 / 连 MCP） |
| `runtime.assembly` | 把解析结果组装成一次 run 的 registry |

解析器**不做权限决策**——访问控制由 run 的 `scopes` / 仓库校验负责。
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Iterable
from typing import Protocol, runtime_checkable

from sec.agent.bindings import ResourceRef
from sec.tools.builtins import BUILTIN_TOOLS
from sec.tools.tool import Tool


class ResolveError(ValueError):
    """资源无法解析（未知 namespace / 资源不存在 / 导入失败）。"""


@runtime_checkable
class ToolResolver(Protocol):
    """把 `ResourceRef` 解析成 `Tool` 的协议（平台可自行实现）。"""

    def resolve(self, ref: ResourceRef) -> Tool: ...


def _reject_version_selection(ref: ResourceRef) -> None:
    """`ResourceRef.version` 目前只有默认值合法。

    **不能静默忽略**：声明了「我要 `exact@v2`」却拿到最新版，是比报错更糟的
    静默失真。当前 SDK 没有版本索引，所以显式拒绝：

    - 内置/代码资源：版本由部署决定，SDK 无权选
    - MCP/HTTP：用 provider 侧的 catalog revision，不是 `ResourceRef.version`

    未来实现版本索引时，把这里换成真解析即可。
    """
    version = ref.version
    if version.mode == "latest_published" and version.revision is None:
        return
    raise ResolveError(
        f"version selection is not supported yet ({ref} @ {version.mode}"
        f"{f'={version.revision}' if version.revision else ''}); "
        f"builtin/python versions are fixed by deployment, "
        f"and MCP tools use the server catalog revision instead"
    )


def _parse_python_target(target: str) -> tuple[str, str]:
    """`myapp.tools:review_file` → (模块, 属性名)。"""
    if ":" not in target:
        raise ResolveError(f"python resource must be 'module:qualname', got {target!r}")
    module_path, _, qualname = target.partition(":")
    if not module_path or not qualname:
        raise ResolveError(f"invalid python resource target: {target!r}")
    return module_path, qualname


class DefaultToolResolver:
    """内置 + Python 模块 + MCP + HTTP 四种 namespace 的解析器。

    - `builtin`：查 `tools/builtins` 的表
    - `python`：`import module` + `getattr(qualname)`，要求该对象已是 `Tool`（`@tool` 装饰过）
    - `mcp` / `http`：由调用方注入 provider（平台侧实现，本 SDK 不内置）

    Example:
        resolver = DefaultToolResolver()
        resolver.resolve(ResourceRef("builtin", "read"))
    """

    def __init__(
        self,
        *,
        builtins: dict[str, Tool] | None = None,
        mcp: Callable[[str], Tool] | None = None,
        http: Callable[[str], Tool] | None = None,
        cache: bool = True,
    ) -> None:
        self._builtins = dict(builtins if builtins is not None else BUILTIN_TOOLS)
        self._mcp = mcp
        self._http = http
        self._cache: dict[tuple[str, str, str, str | None], Tool] = {}
        self._use_cache = cache

    def resolve(self, ref: ResourceRef) -> Tool:
        """按 namespace 解析；未知或不可用时抛 `ResolveError`。"""
        # 缓存 key 必须含版本：否则 `builtin:read` 先被解析一次后，带
        # `exact@v2` 的引用会命中同一 key 直接返回旧结果——版本选择被静默忽略。
        key = (ref.namespace, ref.resource_id, ref.version.mode, ref.version.revision)
        if self._use_cache and key in self._cache:
            return self._cache[key]

        tool = self._resolve_uncached(ref)
        if self._use_cache:
            self._cache[key] = tool
        return tool

    def resolve_all(self, refs: Iterable[ResourceRef]) -> tuple[Tool, ...]:
        return tuple(self.resolve(ref) for ref in refs)

    def _resolve_uncached(self, ref: ResourceRef) -> Tool:
        ns, target = ref.namespace, ref.resource_id
        _reject_version_selection(ref)

        if ns == "builtin":
            tool = self._builtins.get(target)
            if tool is None:
                raise ResolveError(
                    f"unknown builtin tool {target!r}; available: {sorted(self._builtins)}"
                )
            return tool

        if ns == "python":
            module_path, qualname = _parse_python_target(target)
            try:
                module = importlib.import_module(module_path)
            except ImportError as exc:
                raise ResolveError(f"cannot import {module_path!r}: {exc}") from exc
            obj = module
            for part in qualname.split("."):
                obj = getattr(obj, part, None)
                if obj is None:
                    raise ResolveError(f"{module_path!r} has no attribute {qualname!r}") from None
            if not isinstance(obj, Tool):
                raise ResolveError(
                    f"{target!r} is not a Tool; decorate it with @tool (got {type(obj).__name__})"
                )
            return obj

        if ns == "mcp":
            if self._mcp is None:
                raise ResolveError(f"mcp resolver not configured (ref={ref})")
            return self._mcp(target)

        if ns == "http":
            if self._http is None:
                raise ResolveError(f"http resolver not configured (ref={ref})")
            return self._http(target)

        raise ResolveError(
            f"unknown resource namespace {ns!r}; expected one of: builtin, python, mcp, http"
        )
