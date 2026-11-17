"""Agent 定义（harness 目录 → REST）。

设计见 `docs/notes/SecGoferServer/api.md` ②。

**agent 存目录不存 DB**：harness 的设计目的就是「可进 git / 可 diff / 可分享」。
进 DB 就失去 diff 能力。

**代价**：多实例部署时目录要共享（NFS / 挂载），否则各实例看到的 agent 不同。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from sec.harness.diff import diff as harness_diff
from sec.harness.loader import LoadedAgent, load_all, save
from sec_server.deps import AgentsDep, UserDep

router = APIRouter(tags=["agents"])


# ── 模型 ────────────────────────────────────────────────


class RuntimeOut(BaseModel):
    max_steps: int | None = None
    max_handoffs: int | None = None
    read_only: bool = False
    """`true` = 只加载 read/grep/ls/find 那批内置工具。**前端要能看见** ——
    否则用户不知道「这个 agent 手里到底有哪些工具」（实测：`lead` 以为是只有
    ls+read，实际连 bash 都有，模型就自己上手了）。"""


class ResourceOut(BaseModel):
    """一个绑定的摘要（alias + 类型 + 目标）。"""

    kind: str
    alias: str
    target: str = ""
    description: str | None = None
    """`tools[]` 的说明覆盖。`ref: agent:` 时**必看**——它决定模型何时委托。"""
    read_only: bool | None = None
    """仅 `kind="agent"`：目标 agent 是否声明了只读（父据此并行）。"""
    max_turns: int | None = None
    """仅 `kind="agent"`：目标的步数上限。"""


class AgentSummaryOut(BaseModel):
    id: str
    name: str
    description: str
    scope: str = "builtin"
    """`builtin`（只读内置）/ `user`（当前用户自己的）。"""
    root: str
    """目录路径 —— 前端用来告诉用户「改的是哪个文件」。"""
    tools: list[ResourceOut]
    skills: list[ResourceOut]
    handoffs: list[ResourceOut]
    runtime: RuntimeOut
    as_subagent: ResourceOut | None = None
    """`None` = 不允许被别的 agent 用 `ref: agent:` 引用（默认）。"""
    instructions: str = ""
    """系统提示词全文。**列表里就带** —— 提示词库 tab 需要一次拿到全部，
    否则要点开每个 agent 各发一次请求（N+1）。"""


class AgentDetailOut(AgentSummaryOut):
    """详情 = 摘要 + 全文提示词（父类已经带 `instructions`，这里不再重复声明）。"""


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


def _resources(
    loaded: LoadedAgent,
    agents: dict[str, LoadedAgent] | None = None,
) -> dict[str, list[ResourceOut]]:
    """一个 agent 的全部绑定 → 前端可渲染的列表。

    `agents` 用来**反查 `ref: agent:` 的目标**——`read_only` / `max_turns`
    声明在目标自己的 `as_subagent` 里，不在调用方的 binding 上。
    """
    bindings = loaded.definition.bindings
    refs = agents or {}

    def _tool(b: Any) -> ResourceOut:
        is_agent = b.ref.namespace == "agent"
        profile = None
        if is_agent:
            target = refs.get(b.ref.resource_id)
            if target is not None:
                profile = target.definition.as_subagent
        return ResourceOut(
            kind="agent" if is_agent else "tool",
            alias=b.alias,
            # **之前用 `getattr(b, "target", "")`** —— binding 上根本没有
            # `target` 这个字段，所以永远是空串（前端看不到指向谁）。
            target=str(b.ref),
            description=getattr(b, "description", None),
            read_only=profile.read_only if profile is not None else None,
            max_turns=profile.max_turns if profile is not None else None,
        )

    return {
        "tools": [_tool(b) for b in bindings.tools],
        "skills": [
            ResourceOut(kind="skill", alias=b.alias, target=str(b.ref)) for b in bindings.skills
        ],
        "handoffs": [
            ResourceOut(
                kind="handoff",
                alias=b.alias,
                target=str(b.ref),
                description=b.description or None,
            )
            for b in bindings.handoffs
        ],
    }


def _summary(
    loaded: LoadedAgent,
    agents: dict[str, LoadedAgent] | None = None,
    scope: str = "builtin",
) -> AgentSummaryOut:
    resources = _resources(loaded, agents)
    runtime = loaded.definition.runtime
    profile = loaded.definition.as_subagent
    return AgentSummaryOut(
        id=loaded.definition.id,
        name=loaded.definition.name,
        description=loaded.definition.description,
        scope=scope,
        root=str(loaded.root),
        tools=resources["tools"],
        skills=resources["skills"],
        handoffs=resources["handoffs"],
        runtime=RuntimeOut(
            max_steps=runtime.max_steps,
            max_handoffs=runtime.max_handoffs,
            read_only=loaded.definition.policy.read_only,
        ),
        as_subagent=(
            ResourceOut(
                kind="agent",
                alias=loaded.definition.name,
                target=f"agent:{loaded.definition.name}",
                read_only=profile.read_only,
                max_turns=profile.max_turns,
            )
            if profile is not None
            else None
        ),
        instructions=loaded.definition.instructions,
    )


def _detail(
    loaded: LoadedAgent,
    agents: dict[str, LoadedAgent] | None = None,
    scope: str = "builtin",
) -> AgentDetailOut:
    summary = _summary(loaded, agents, scope)
    # `AgentDetailOut` 继承 `AgentSummaryOut`，`instructions` 已经包含在
    # `model_dump()` 里（父类字段），**不能再传一次**，否则
    # `TypeError: got multiple values for keyword argument 'instructions'`。
    return AgentDetailOut(**summary.model_dump())


def _require(agents: dict[str, LoadedAgent], agent_id: str) -> LoadedAgent:
    loaded = agents.get(agent_id)
    if loaded is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"agent not found: {agent_id}")
    return loaded


# ── 端点 ────────────────────────────────────────────────


@router.get("/agents")
async def list_agents(agents: AgentsDep, user_id: UserDep) -> AgentsOut:
    registry = agents.registry_for(user_id)
    return AgentsOut(
        items=[
            _summary(loaded, registry, agents.scope_for(user_id, name))
            for name, loaded in registry.items()
        ],
        error=agents.error_for(user_id),
    )


@router.get("/agents/{agent_id}")
async def get_agent(agent_id: str, agents: AgentsDep, user_id: UserDep) -> AgentDetailOut:
    registry = agents.registry_for(user_id)
    return _detail(_require(registry, agent_id), registry, agents.scope_for(user_id, agent_id))


@router.put("/agents/{agent_id}")
async def put_agent(
    agent_id: str, body: AgentPatch, agents: AgentsDep, user_id: UserDep
) -> AgentDetailOut:
    """改声明并写回**当前用户**的目录。builtin 只读，403。

    只改 `harness.yaml` / `instructions.md` 里那几个字段 —— 绑定关系
    （工具 / 技能 / handoff）不从 REST 改：那是目录结构的表达，改了要重解析。
    """
    from dataclasses import replace

    registry = agents.registry_for(user_id)
    loaded = _require(registry, agent_id)
    if agents.scope_for(user_id, agent_id) == "builtin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "builtin agent 只读，不能修改")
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
    # 写盘后重载该用户目录（yaml 是唯一真相，不在内存里改状态）
    agents.reload(user_id)
    registry = agents.registry_for(user_id)
    return _detail(_require(registry, agent_id), registry, "user")


@router.get("/agents/{agent_id}/diff")
async def diff_agent(
    agent_id: str, against: str, agents: AgentsDep, user_id: UserDep
) -> list[DiffOut]:
    """和另一份目录里的同名 agent 比较（`against` = 目录路径）。"""
    registry = agents.registry_for(user_id)
    current = _require(registry, agent_id)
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
