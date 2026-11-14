"""护栏（guardrail）配置的 REST 端点。

`GET /api/guardrails` 返回 **33 个 builtin validator 的自描述 + 当前开关/参数**，
前端照着 `params` 自动生成表单 —— 不用为每个 validator 手写一份 UI。

`PATCH /api/guardrails/{name}` 改开关和参数。**改完立刻生效于下一个 run**：
`RunManager.bus_for()` 每次建 bus 都会 `GuardrailStore.build()` 一次。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from sec_server.deps import GuardrailsDep, UserDep

router = APIRouter(tags=["guardrails"])


class ParamOut(BaseModel):
    name: str
    type: str
    """`string` / `list[string]` / `int` / `float` / `bool` / `choice:a|b` / 带 `?` = 可空。"""
    required: bool
    description: str = ""
    default: Any = None
    example: str = ""
    """表单 placeholder（如 `违禁词\n竞品名`）—— 手写在 SDK 的 `_EXAMPLES` 表里。"""


class GuardrailOut(BaseModel):
    id: str
    """实例 id（`BanList#1`）。同一个 validator 可以有多条。"""
    validator: str
    title: str
    summary: str
    on: list[str]
    on_fail: str
    is_llm: bool
    """LLM 式：跑一轮有模型调用成本。"""
    locked: bool
    """内置不可关（`ToolCallApproval`）——UI 里显示开关但禁用。"""
    enabled: bool
    values: dict[str, Any]
    triggers: int = 0
    """本进程内触发过几次（重启清零）。调参时用它确认「真的拦住了」。"""
    params: list[ParamOut]
    available_on: list[str] = Field(default_factory=list)
    """这个 validator **可以**挂的事件（挂载点多选用）。"""
    event_docs: dict[str, str] = Field(default_factory=dict)
    """挂载点的含义（`input` → 「用户输入之后、调模型之前…」）。"""
    action_docs: dict[str, str] = Field(default_factory=dict)
    """失败动作的含义（`fix` → 「自动修正后继续…」）。"""
    prompt_preview: str = ""
    """LLM 式的提示词预览。**只读** —— 允许改等于让护栏能被绕过。"""


class GuardrailsOut(BaseModel):
    items: list[GuardrailOut]


class GuardrailPatch(BaseModel):
    enabled: bool | None = None
    values: dict[str, Any] | None = Field(default=None)
    on: list[str] | None = None
    """挂载点覆盖（B 场景：同一个 validator 挂到不同阶段）。"""
    on_fail: str | None = None


class GuardrailCreateBody(BaseModel):
    validator: str


@router.get("/guardrails")
async def list_guardrails(store: GuardrailsDep, user: UserDep) -> GuardrailsOut:
    """**当前用户**的护栏实例（每个用户自己一套，互不影响）。"""
    return GuardrailsOut(items=[GuardrailOut(**item) for item in store.as_items(user)])


@router.get("/guardrails/specs")
async def list_guardrail_specs(store: GuardrailsDep) -> dict[str, Any]:
    """可新建的 validator 清单（「新建护栏」选择器用）。"""
    return {"items": store.as_specs()}


@router.post("/guardrails", status_code=status.HTTP_201_CREATED)
async def create_guardrail(
    body: GuardrailCreateBody, store: GuardrailsDep, user: UserDep
) -> GuardrailOut:
    """给同一个 validator **再加一个实例**（`BanList#1` → `BanList#2`）。

    两个实例可以挂不同事件、配不同参数 —— SDK 的 `ValidatorConfig` 支持
    per-instance 的 `on`，所以这是纯存储层的事。
    """
    try:
        instance = await store.create(body.validator, user)
    except KeyError as exc:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"validator not found: {body.validator}"
        ) from exc
    created = next(item for item in store.as_items(user) if item["id"] == instance.id)
    return GuardrailOut(**created)


@router.patch("/guardrails/{instance_id}")
async def patch_guardrail(
    instance_id: str, body: GuardrailPatch, store: GuardrailsDep, user: UserDep
) -> GuardrailOut:
    # 只在自己的实例里找 —— 拿别人的 id 直接 404，不是 403（不泄露存在性）
    current = next((item for item in store.as_items(user) if item["id"] == instance_id), None)
    if current is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"instance not found: {instance_id}")
    if current["locked"] and body.enabled is False:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"{current['validator']} 是审批链的核心，不能关闭"
        )
    try:
        await store.update(
            instance_id,
            enabled=body.enabled,
            on=tuple(body.on) if body.on is not None else None,
            on_fail=body.on_fail,
            params=dict(body.values) if body.values is not None else None,
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    updated = next(item for item in store.as_items(user) if item["id"] == instance_id)
    return GuardrailOut(**updated)


@router.delete("/guardrails/{instance_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_guardrail(instance_id: str, store: GuardrailsDep, user: UserDep) -> None:
    if instance_id not in {item["id"] for item in store.as_items(user)}:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"instance not found: {instance_id}")
    try:
        await store.delete(instance_id)
    except KeyError as exc:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"instance not found: {instance_id}"
        ) from exc


__all__ = ["router"]
