"""harness 目录 → 可用 agent 的注册表（server 侧的运行期缓存）。

## 职责

1. 启动时 `load_all(workspace/agents)`，把 `LoadedAgent` 收进字典
2. `PUT /agents/{id}` 写盘后 `reload()` —— **yaml 是唯一真相**，不在内存里改状态
3. `Agent.run` 需要的 `Agent` 实例从这里取

## 关键决策

### ① 加载失败**不阻止启动**

`harness.load_all()` 是严格的（任何一个坏目录都报错）。一个坏 yaml 让整个 server
起不来，用户连「哪份 yaml 坏了」都看不到。

所以捕获异常 → `registry = {}` + `error = "..."`，由 `GET /agents` 如实返回。
**UI 能显示原因，比进程退出有用。**

### ② 目录为空时回退到内置 agent

`workspace/agents` 可能压根不存在（刚 clone 的仓库）。这时 `factory()` 返回一个
通用的内置 agent —— 让「打开就能聊」成立，而不是 500。

### ③ 不在内存里改 `LoadedAgent`

`PUT` 走「写盘 → 重新 `load_all`」。看起来很重，但保证「重启后行为一致」：
没有任何状态只活在进程内存里。
"""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from typing import Any

from sec.agent.agent import Agent
from sec.config.settings import Settings
from sec.harness.loader import LoadedAgent, load_all
from sec.orchestration.subagent import ResolvedSubagent, expand_agent_refs

logger = logging.getLogger(__name__)

__all__ = ["AgentRegistry"]

#: SDK 自带的示例目录名（`src/sec/harness/` 下）
_BUILTIN_EXAMPLES = frozenset({"code-reviewer", "fixer"})


def _builtin_example_dir() -> Path | None:
    """SDK 包内的 `harness/` 目录（含示例 agent）。"""
    try:
        import sec.harness as pkg

        path = Path(pkg.__file__).parent
        return path if (path / "code-reviewer").is_dir() else None
    except Exception:  # noqa: BLE001
        return None


class AgentRegistry:
    """harness 目录的可重载视图。"""

    def __init__(
        self,
        directory: Path,
        *,
        settings: Settings,
        default_id: str = "assistant",
    ) -> None:
        self._dir = directory
        self._default_id = default_id
        # **`Settings` 只为 `ref: agent:` 的装配服务**（`as_tool` 需要它建子 run
        # 的配置）。没有子 agent 的 harness 用不上，但传进来是无害的。
        self._settings = settings
        self._agents: dict[str, LoadedAgent] = {}
        #: `ref: agent:` 展开后的 Agent（同一个 B 被 A、D、E 引用时只建一次）
        self._expanded: dict[str, Agent] = {}
        self._error: str | None = None
        self.reload()

    # ── 查询 ──

    @property
    def registry(self) -> dict[str, LoadedAgent]:
        return self._agents

    @property
    def error(self) -> str | None:
        return self._error

    @property
    def directory(self) -> Path:
        return self._dir

    # ── 加载 ──

    def _has_agent_dirs(self) -> bool:
        """目录里有没有**可用的** agent（至少含 `harness.yaml`）。

        `load_all` 对全空目录抛 `HarnessError: no agent directories` —— 那是合理的
        （显式错误好过静默空表），但对**注册表**来说「空目录」和「目录不存在」
        是一回事：都该回退到内置示例。否则用户只是把自定义 agent 删光，
        前端就变成一个红色错误提示（实测踩过）。
        """
        if not self._dir.is_dir():
            return False
        try:
            return any(
                (child / "harness.yaml").is_file()
                for child in self._dir.iterdir()
                if child.is_dir()
            )
        except OSError:  # 权限问题当「没有」，宁可用内置示例
            return False

    def reload(self) -> None:
        """重新扫目录。失败时保留上一次的结果（不比空表更糟）。

        目录不存在**或空**时**回退到 SDK 自带示例**（只读）：刚 clone 的仓库 /
        刚起的容器 `/data/agents` 是空的，前端「智能体组件」页不该一个 agent 都没有。
        用户在自己的目录里放东西后，回退自动失效。
        """
        if not self._has_agent_dirs():
            builtin = _builtin_example_dir()
            if builtin is not None:
                try:
                    self._agents = {
                        name: loaded
                        for name, loaded in load_all(builtin).items()
                        if name in _BUILTIN_EXAMPLES
                    }
                    self._expanded.clear()
                    self._error = None
                    logger.info("agent 目录为空或不存在，回退到 SDK 内置示例: %s", builtin)
                    return
                except Exception as exc:  # noqa: BLE001
                    self._error = f"{type(exc).__name__}: {exc}"
                    return
            self._agents = {}
            self._error = f"agent 目录为空或不存在: {self._dir}"
            return
        try:
            self._agents = load_all(self._dir)
            self._expanded.clear()  # yaml 变了，展开结果作废
            self._error = None
        except Exception as exc:  # noqa: BLE001 — 坏 yaml 要让用户看见，不是崩进程
            self._error = f"{type(exc).__name__}: {exc}"
            logger.warning("agent 目录加载失败（沿用上一次结果）: %s", self._error)

    # ── 子 agent 展开（`ref: agent:`）──

    def _key_for(self, wanted: str) -> str | None:
        """`id` 或 `name` → registry 的内部键（= `harness.yaml` 的 `name`）。

        **两者都得能用**：`GET /agents` 返回的是 `definition.id`，而
        `ref: agent:` / `handoffs.target` 用的是 `name`。只支持一种的话，
        前端选中的 agent 会静默回退到通用 agent（实测：`id: zz-sup` /
        `name: zz-supervisor` → 选中 `zz-sup` 拿到的是空工具的通用 agent）。
        """
        if wanted in self._agents:
            return wanted
        for key, loaded in self._agents.items():
            if loaded.definition.id == wanted:
                return key
        return None

    def _expand(self, agent_id: str, depth: int = 0) -> Agent | None:
        """把 `bindings.tools` 里 `ref: agent:<id>` 的条目展开成真的 `as_tool`。

        递归：A 引用 B 时拿到的必须是**已展开的 B**（B 可能又引用 C）。
        同一个 id 只建一次（`_expanded` 缓存）—— 否则 A、D、E 各建一份，
        子 agent 的工具注册表会重复构造（MCP 会重复连）。

        `None` 表示 id 不存在；`ValueError` 表示配置错（无 `as_subagent` /
        自我引用 / 只读不实 / 深度超限），**由调用方决定要不要降级**。
        """
        cached = self._expanded.get(agent_id)
        if cached is not None:
            return cached
        key = self._key_for(agent_id)
        if key is None:
            return None
        agent_id = key
        loaded = self._agents.get(agent_id)
        if loaded is None:
            return None
        # **`agent:` 的引用不能是空手指**：装配后要缓存，所以先占位防递归自引用
        # （真正的自引用校验在 `expand_agent_refs(owner=)` 里）。
        self._expanded[agent_id] = loaded.agent

        def resolve(ref_id: str) -> ResolvedSubagent | None:
            sub = self._expand(ref_id, depth + 1)
            if sub is None:
                return None
            sub_key = self._key_for(ref_id)
            if sub_key is None:
                return None
            profile = self._agents[sub_key].definition.as_subagent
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
                owner=agent_id,
                depth=depth,
            )
        except ValueError:
            self._expanded.pop(agent_id, None)  # 失败不留脏缓存
            raise
        if not sub_tools:
            self._expanded[agent_id] = loaded.agent
            return loaded.agent
        # **必须把最终结果写回缓存**——上面的占位只是为了防递归自引用。
        # 不写回来的话每次 `agent_for` 都重建一次：子 agent 的工具/技能/MCP
        # 会重复构造（MCP 会重复连），缓存等于没有（实测过）。
        agent = replace(loaded.agent, tools=(*loaded.agent.tools, *sub_tools))
        self._expanded[agent_id] = agent
        return agent

    # ── run 用 ──

    def agent_for(self, agent_id: str | None) -> Agent:
        """按 id 取 `Agent`；没指定或找不到就回退到内置通用 agent。

        **不在这里报错**：用户点「发送」时不该因为「agent id 拼错了」拿到 404，
        消息应该照常发出去（最多用的不是他想要的 agent）。要严格校验请走
        `GET /agents/{id}`。
        """
        wanted = (agent_id or self._default_id).strip()
        key = self._key_for(wanted)
        if key is not None:
            try:
                expanded = self._expand(key)
            except ValueError as exc:
                # **不让「子 agent 配错」把消息堵住**：和未知 agent id 同一原则——
                # 用未展开的版本发出去（少能力，不是 500）。
                logger.warning("子 agent 装配失败，回退到未展开版本: %s", exc)
                expanded = None
            return expanded or self._agents[key].agent
        return Agent(
            name=wanted or self._default_id,
            instructions="你是乐于助人的助手。需要时使用工具，最后用一句话总结结论。",
        )

    def corpora_for(self, agent_id: str | None) -> tuple[str, ...]:
        """这个 agent 在 `KnowledgeBinding` 里配的语料库。

        **这是它的能力边界**：会话只能在此基础上**追加**，不能删减
        （用户加 `knowledge_corpora` 时只增不减）。
        """
        wanted = (agent_id or self._default_id).strip()
        key = self._key_for(wanted)
        if key is None:
            return ()
        loaded = self._agents[key]
        return tuple(binding.ref.resource_id for binding in loaded.definition.bindings.knowledge)

    def name_of(self, agent_id: str | None) -> str:
        """展示名（找不到就回原 id，空则回 default）。"""
        wanted = (agent_id or self._default_id).strip()
        key = self._key_for(wanted)
        if key is None:
            return wanted
        return self._agents[key].definition.name

    def summary(self) -> dict[str, Any]:
        return {"count": len(self._agents), "error": self._error, "directory": str(self._dir)}
