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
from pathlib import Path
from typing import Any

from sec.agent.agent import Agent
from sec.harness.loader import LoadedAgent, load_all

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

    def __init__(self, directory: Path, *, default_id: str = "assistant") -> None:
        self._dir = directory
        self._default_id = default_id
        self._agents: dict[str, LoadedAgent] = {}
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

    def reload(self) -> None:
        """重新扫目录。失败时保留上一次的结果（不比空表更糟）。

        目录不存在时**回退到 SDK 自带示例**（只读）：刚 clone 的仓库 / 刚起的容器
        `/data/agents` 是空的，前端「扩展能力」页不该一个 agent 都没有。
        用户在自己的目录里放东西后，回退自动失效。
        """
        if not self._dir.is_dir():
            builtin = _builtin_example_dir()
            if builtin is not None:
                try:
                    self._agents = {
                        name: loaded
                        for name, loaded in load_all(builtin).items()
                        if name in _BUILTIN_EXAMPLES
                    }
                    self._error = None
                    logger.info("agent 目录不存在，回退到 SDK 内置示例: %s", builtin)
                    return
                except Exception as exc:  # noqa: BLE001
                    self._error = f"{type(exc).__name__}: {exc}"
                    return
            self._agents = {}
            self._error = f"agent 目录不存在: {self._dir}"
            return
        try:
            self._agents = load_all(self._dir)
            self._error = None
        except Exception as exc:  # noqa: BLE001 — 坏 yaml 要让用户看见，不是崩进程
            self._error = f"{type(exc).__name__}: {exc}"
            logger.warning("agent 目录加载失败（沿用上一次结果）: %s", self._error)

    # ── run 用 ──

    def agent_for(self, agent_id: str | None) -> Agent:
        """按 id 取 `Agent`；没指定或找不到就回退到内置通用 agent。

        **不在这里报错**：用户点「发送」时不该因为「agent id 拼错了」拿到 404，
        消息应该照常发出去（最多用的不是他想要的 agent）。要严格校验请走
        `GET /agents/{id}`。
        """
        wanted = (agent_id or self._default_id).strip()
        loaded = self._agents.get(wanted)
        if loaded is not None:
            return loaded.agent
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
        loaded = self._agents.get(wanted)
        if loaded is None:
            return ()
        return tuple(binding.ref.resource_id for binding in loaded.definition.bindings.knowledge)

    def name_of(self, agent_id: str | None) -> str:
        """展示名（找不到就回原 id，空则回 default）。"""
        wanted = (agent_id or self._default_id).strip()
        loaded = self._agents.get(wanted)
        return loaded.definition.name if loaded is not None else wanted

    def summary(self) -> dict[str, Any]:
        return {"count": len(self._agents), "error": self._error, "directory": str(self._dir)}
