"""harness 目录 → 可用 agent 的注册表（server 侧的运行期缓存）。

## 供给模型

用户可见的 agent = **builtin（SDK 的 `src/sec/harness/`）+ 每用户目录（`workspace/{user_id}/`）**：

- builtin：只读，所有用户共享，随 SDK 发布。
- user：`workspace/{user_id}/xxx`，仅自己可见，同名时覆盖 builtin（shadow）。

设计见 `docs/notes/SecGoferServer/agents.md`。

## 关键决策

### ① 加载失败**不阻止启动**

`harness.load_all()` 是严格的（任何一个坏目录都报错）。一个坏 yaml 让整个 server
起不来，用户连「哪份 yaml 坏了」都看不到。所以捕获异常 → `error` 字段，由
`GET /agents` 如实返回。

### ② builtin 兜底

用户自己的目录可能压根不存在（刚起的容器）。builtin 始终加载，保证「打开就能聊」。

### ③ 每用户目录懒加载 + 缓存

第一次为某 user 取 agent 时才 `load_all(workspace/{user_id})`，之后缓存。单个用户的
坏 yaml 只影响他自己，不影响别人。

### ④ 不在内存里改 `LoadedAgent`

`PUT` 走「写盘 → 重新 load」，不在内存里改状态。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from urllib.parse import quote

from sec.agent.agent import Agent
from sec.config.settings import Settings
from sec.harness.loader import LoadedAgent, load_all
from sec.orchestration.subagent import ResolvedSubagent, expand_agent_refs

logger = logging.getLogger(__name__)

__all__ = ["AgentRegistry"]


def _builtin_dir() -> Path | None:
    """SDK 包内的 `harness/` 目录（builtin agent）。"""
    try:
        import sec.harness as pkg

        path = Path(pkg.__file__).parent
        return path if (path / "code-reviewer").is_dir() else None
    except Exception:  # noqa: BLE001
        return None


@dataclass(frozen=True, slots=True)
class _UserAgents:
    """一个用户目录的加载结果。

    `signature` 是「目录快照」（每个 agent 目录名 + `harness.yaml` 的 mtime）。
    每次取用前比一次：**文件系统是唯一真相**，用户在宿主上增删/改 yaml 后
    不用重启 server 或调 PUT 就能生效。
    """

    agents: dict[str, LoadedAgent]
    error: str | None
    signature: tuple[tuple[str, float], ...] = ()


class AgentRegistry:
    """builtin + 每用户目录的合并视图（按需加载）。"""

    def __init__(
        self,
        workspace: Path,
        *,
        settings: Settings,
        provider: Any = None,
        default_id: str = "assistant",
    ) -> None:
        self._workspace = workspace
        self._default_id = default_id
        # **`Settings` 只为 `ref: agent:` 的装配服务**（`as_tool` 需要它建子 run）。
        self._settings = settings
        #: 注入的子 run provider（测试 / 宿主覆盖）；None = 子 run 按 settings 自建。
        self._provider = provider
        self._builtin: dict[str, LoadedAgent] = {}
        self._builtin_error: str | None = None
        #: 每用户目录（懒加载 + 缓存），key = 原始 user_id
        self._users: dict[str, _UserAgents] = {}
        #: `ref: agent:` 展开后的 Agent，key = (user_id, agent_id)
        self._expanded: dict[tuple[str, str], Agent] = {}
        self._load_builtin()

    # ── 查询 ──

    @property
    def workspace(self) -> Path:
        return self._workspace

    def user_dir(self, user_id: str) -> Path:
        """该用户的 agent 目录 = `workspace/{encoded_user_id}/`。"""
        return self._workspace / quote(user_id, safe="")

    def registry_for(self, user_id: str) -> dict[str, LoadedAgent]:
        """合并视图：user 覆盖 builtin（shadow）。"""
        return {**self._builtin, **self._user_agents(user_id).agents}

    def error_for(self, user_id: str) -> str | None:
        return self._builtin_error or self._user_agents(user_id).error

    def scope_for(self, user_id: str, agent_id: str) -> str:
        """`builtin` / `user` —— 前端据此显示「只读内置」还是「我的」。"""
        if agent_id in self._user_agents(user_id).agents:
            return "user"
        return "builtin"

    # ── 加载 ──

    def _load_builtin(self) -> None:
        builtin = _builtin_dir()
        if builtin is None:
            self._builtin = {}
            self._builtin_error = "builtin 目录不可用"
            return
        try:
            self._builtin = load_all(builtin)
            self._builtin_error = None
        except Exception as exc:  # noqa: BLE001 — 坏 yaml 不阻止启动
            self._builtin = {}
            self._builtin_error = f"{type(exc).__name__}: {exc}"

    def _user_signature(self, directory: Path) -> tuple[tuple[str, float], ...]:
        """目录快照：每个 agent 子目录 + 它 `harness.yaml` 的 mtime。

        只 stat，不读内容——N 个 agent 就 N+1 次 `stat`，比每次 `load_all`（读
        yaml + 解析工具/技能）便宜得多。
        """
        if not directory.is_dir():
            return ()
        try:
            items: list[tuple[str, float]] = []
            for child in sorted(directory.iterdir()):
                if not child.is_dir():
                    continue
                harness = child / "harness.yaml"
                try:
                    mtime = harness.stat().st_mtime if harness.is_file() else 0.0
                except OSError:
                    mtime = 0.0
                items.append((child.name, mtime))
            return tuple(items)
        except OSError:
            return ()

    def _user_agents(self, user_id: str) -> _UserAgents:
        directory = self.user_dir(user_id)
        signature = self._user_signature(directory)
        cached = self._users.get(user_id)
        if cached is not None and cached.signature == signature:
            return cached
        # 目录变了（新增/删除/改了 harness.yaml）→ 重扫 + 作废展开缓存
        self._expanded = {
            (uid, aid): agent for (uid, aid), agent in self._expanded.items() if uid != user_id
        }
        if not signature:
            cached = _UserAgents(agents={}, error=None, signature=signature)
        else:
            try:
                cached = _UserAgents(agents=load_all(directory), error=None, signature=signature)
            except Exception as exc:  # noqa: BLE001 — 单个用户坏 yaml 只影响他自己
                cached = _UserAgents(
                    agents={}, error=f"{type(exc).__name__}: {exc}", signature=signature
                )
                logger.warning("用户 agent 目录加载失败（user=%s）: %s", user_id, cached.error)
        self._users[user_id] = cached
        return cached

    def reload(self, user_id: str | None = None) -> None:
        """重载。`user_id=None` 重载 builtin + 清空全部用户缓存；否则只清该用户。"""
        if user_id is None:
            self._load_builtin()
            self._users.clear()
            self._expanded.clear()
        else:
            self._users.pop(user_id, None)
            self._expanded = {
                (uid, aid): agent for (uid, aid), agent in self._expanded.items() if uid != user_id
            }

    # ── 子 agent 展开（`ref: agent:`）──

    def _key_for(self, user_id: str, wanted: str) -> str | None:
        """`id` 或 `name` → 合并视图的内部键（= `harness.yaml` 的 `name`）。"""
        registry = self.registry_for(user_id)
        if wanted in registry:
            return wanted
        for key, loaded in registry.items():
            if loaded.definition.id == wanted:
                return key
        return None

    def _expand(self, user_id: str, agent_id: str, depth: int = 0) -> Agent | None:
        """把 `bindings.tools` 里 `ref: agent:<id>` 的条目展开成真的 `as_tool`。

        `None` 表示 id 不存在；`ValueError` 表示配置错（无 `as_subagent` /
        自我引用 / 只读不实 / 深度超限），**由调用方决定要不要降级**。
        """
        cache_key = (user_id, agent_id)
        cached = self._expanded.get(cache_key)
        if cached is not None:
            return cached
        key = self._key_for(user_id, agent_id)
        if key is None:
            return None
        registry = self.registry_for(user_id)
        loaded = registry.get(key)
        if loaded is None:
            return None
        self._expanded[cache_key] = loaded.agent

        def resolve(ref_id: str) -> ResolvedSubagent | None:
            sub = self._expand(user_id, ref_id, depth + 1)
            if sub is None:
                return None
            sub_key = self._key_for(user_id, ref_id)
            if sub_key is None:
                return None
            profile = registry[sub_key].definition.as_subagent
            if profile is None:
                raise ValueError(
                    f"agent {ref_id!r} is referenced as a subagent but does not declare "
                    f"`as_subagent` in its harness.yaml"
                )
            return ResolvedSubagent(agent=sub, profile=profile)

        try:
            sub_tools = expand_agent_refs(
                loaded.definition.bindings.tools,
                resolve,
                settings=self._settings,
                provider=self._provider,
                owner=agent_id,
                depth=depth,
            )
        except ValueError:
            self._expanded.pop(cache_key, None)
            raise
        if not sub_tools:
            self._expanded[cache_key] = loaded.agent
            return loaded.agent
        agent = replace(loaded.agent, tools=(*loaded.agent.tools, *sub_tools))
        self._expanded[cache_key] = agent
        return agent

    # ── run 用 ──

    def agent_for(self, user_id: str, agent_id: str | None) -> Agent:
        """按 id 取 `Agent`；没指定或找不到就回退到内置通用 agent。"""
        wanted = (agent_id or self._default_id).strip()
        key = self._key_for(user_id, wanted)
        if key is not None:
            try:
                expanded = self._expand(user_id, key)
            except ValueError as exc:
                logger.warning("子 agent 装配失败，回退到未展开版本: %s", exc)
                expanded = None
            return expanded or self.registry_for(user_id)[key].agent
        return Agent(
            name=wanted or self._default_id,
            instructions="你是乐于助人的助手。需要时使用工具，最后用一句话总结结论。",
        )

    def agent_with_tool(self, user_id: str, tool_name: str, prefer: str = "") -> Agent:
        """找一个 registry 里**确实有** `tool_name` 的 agent（优先 `prefer`）。

        为什么需要：旧版本的 `PendingApproval` 没有 `agent` 字段，只能回退到
        `session.agent_id`（那是用户选的，交接后可能不是当前执行者）—— 直接
        `approve()` 会写成 `tool not found`。这里按「谁手里有这把工具」兜底。
        """
        registry = self.registry_for(user_id)
        names = ([prefer] if prefer and prefer in registry else []) + [
            key for key in registry if key != prefer
        ]
        for name in names:
            candidate = self.agent_for(user_id, name)
            if candidate.registry().get(tool_name) is not None:
                return candidate
        return self.agent_for(user_id, prefer or None)

    def corpora_for(self, user_id: str, agent_id: str | None) -> tuple[str, ...]:
        """这个 agent 在 `KnowledgeBinding` 里配的语料库。"""
        wanted = (agent_id or self._default_id).strip()
        key = self._key_for(user_id, wanted)
        if key is None:
            return ()
        loaded = self.registry_for(user_id)[key]
        return tuple(binding.ref.resource_id for binding in loaded.definition.bindings.knowledge)

    def name_of(self, user_id: str, agent_id: str | None) -> str:
        """展示名（找不到就回原 id，空则回 default）。"""
        wanted = (agent_id or self._default_id).strip()
        key = self._key_for(user_id, wanted)
        if key is None:
            return wanted
        return self.registry_for(user_id)[key].definition.name

    def summary(self) -> dict[str, Any]:
        return {
            "builtin": len(self._builtin),
            "workspace": str(self._workspace),
        }
