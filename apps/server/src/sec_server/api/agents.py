"""Agent 定义（harness 目录 → REST）。

设计见 `docs/notes/SecGoferServer/api.md` ②。

**agent 存目录不存 DB**：harness 的设计目的就是「可进 git / 可 diff / 可分享」。
进 DB 就失去 diff 能力。

**代价**：多实例部署时目录要共享（NFS / 挂载），否则各实例看到的 agent 不同。
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from sec.harness.diff import diff as harness_diff
from sec.harness.loader import LoadedAgent, load_all, save
from sec_server.deps import AgentsDep

router = APIRouter(tags=["agents"])


# ── 模型 ────────────────────────────────────────────────


class RuntimeOut(BaseModel):
    max_steps: int | None = None
    max_handoffs: int | None = None


class ResourceOut(BaseModel):
    """一个绑定的摘要（alias + 类型 + 目标）。"""

    kind: str
    alias: str
    target: str = ""


class AgentSummaryOut(BaseModel):
    id: str
    name: str
    description: str
    root: str
    """目录路径 —— 前端用来告诉用户「改的是哪个文件」。"""
    tools: list[ResourceOut]
    skills: list[ResourceOut]
    handoffs: list[ResourceOut]
    runtime: RuntimeOut


class AgentDetailOut(AgentSummaryOut):
    instructions: str


class AgentsOut(BaseModel):
    items: list[AgentSummaryOut]
    error: str | None = None
    """`load_all` 失败时的原因（一个坏 yaml 不该让整个 server 起不来）。"""


class AgentPatch(BaseModel):
    """只允许改这三样 —— 绑定关系和 id 由目录决定，不从 REST 改。"""

    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = None
    instructions: str | None = None
    max_steps: int | None = Field(default=None, ge=0)
    max_handoffs: int | None = Field(default=None, ge=0)


class DiffOut(BaseModel):
    field: str
    before: str
    after: str


# ── 工具 ────────────────────────────────────────────────


def _resources(loaded: LoadedAgent) -> dict[str, list[ResourceOut]]:
    bindings = loaded.definition.bindings
    return {
        "tools": [
            ResourceOut(kind="tool", alias=b.alias, target=str(getattr(b, "target", "")))
            for b in bindings.tools
        ],
        "skills": [
            ResourceOut(kind="skill", alias=b.alias, target=str(getattr(b, "target", "")))
            for b in bindings.skills
        ],
        "handoffs": [
            ResourceOut(kind="handoff", alias=b.alias, target=str(getattr(b, "target", "")))
            for b in bindings.handoffs
        ],
    }


def _summary(loaded: LoadedAgent) -> AgentSummaryOut:
    resources = _resources(loaded)
    runtime = loaded.definition.runtime
    return AgentSummaryOut(
        id=loaded.definition.id,
        name=loaded.definition.name,
        description=loaded.definition.description,
        root=str(loaded.root),
        tools=resources["tools"],
        skills=resources["skills"],
        handoffs=resources["handoffs"],
        runtime=RuntimeOut(max_steps=runtime.max_steps, max_handoffs=runtime.max_handoffs),
    )


def _detail(loaded: LoadedAgent) -> AgentDetailOut:
    summary = _summary(loaded)
    return AgentDetailOut(**summary.model_dump(), instructions=loaded.definition.instructions)


def _require(agents: dict[str, LoadedAgent], agent_id: str) -> LoadedAgent:
    loaded = agents.get(agent_id)
    if loaded is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"agent not found: {agent_id}")
    return loaded


# ── 端点 ────────────────────────────────────────────────


@router.get("/agents")
async def list_agents(agents: AgentsDep) -> AgentsOut:
    state = agents
    return AgentsOut(
        items=[_summary(loaded) for loaded in state.registry.values()],
        error=state.error,
    )


@router.get("/agents/{agent_id}")
async def get_agent(agent_id: str, agents: AgentsDep) -> AgentDetailOut:
    return _detail(_require(agents.registry, agent_id))


@router.put("/agents/{agent_id}")
async def put_agent(agent_id: str, body: AgentPatch, agents: AgentsDep) -> AgentDetailOut:
    """改声明并写回目录。

    只改 `harness.yaml` / `instructions.md` 里那几个字段 —— 绑定关系
    （工具 / 技能 / handoff）不从 REST 改：那是目录结构的表达，改了要重解析。
    """
    from dataclasses import replace

    loaded = _require(agents.registry, agent_id)
    definition = loaded.definition
    if body.name is not None:
        definition = replace(definition, name=body.name)
    if body.description is not None:
        definition = replace(definition, description=body.description)
    if body.instructions is not None:
        definition = replace(definition, instructions=body.instructions)
    runtime = definition.runtime
    if body.max_steps is not None or body.max_handoffs is not None:
        runtime = replace(
            runtime,
            max_steps=body.max_steps if body.max_steps is not None else runtime.max_steps,
            max_handoffs=(
                body.max_handoffs if body.max_handoffs is not None else runtime.max_handoffs
            ),
        )
        definition = replace(definition, runtime=runtime)

    # `save` 只读 `definition` + `root`（`agent` 不参与写盘），所以这里传旧实例即可
    save(LoadedAgent(definition=definition, agent=loaded.agent, root=loaded.root))
    # 写盘后重载整个目录（yaml 是唯一真相，不在内存里改状态）
    agents.reload()
    return _detail(_require(agents.registry, agent_id))


@router.get("/agents/{agent_id}/diff")
async def diff_agent(agent_id: str, against: str, agents: AgentsDep) -> list[DiffOut]:
    """和另一份目录里的同名 agent 比较（`against` = 目录路径）。

    `against` 走的是「另一个 harness 目录」，不是版本号 —— git 已经管版本了，
    这里只要「两个目录有什么不同」。
    """
    current = _require(agents.registry, agent_id)
    other_root = Path(against).expanduser()  # noqa: ASYNC240 — 见下
    # 这是磁盘 IO（扫整个目录），但只在用户主动点「比较」时走一次；
    # `run_in_threadpool` 反而让错误栈更难读。列表页不碰它。
    if not other_root.is_dir():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"not a directory: {against}")
    others = load_all(other_root)
    other = others.get(agent_id)
    if other is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"agent not found in {against}: {agent_id}")
    changes = harness_diff(other.definition, current.definition)
    return [DiffOut(field=c.field, before=c.before, after=c.after) for c in changes.changes]


__all__ = ["router"]
