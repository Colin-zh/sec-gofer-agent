"""审批规则（「批准并记住」）的 ORM + REST。"""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from sec.storage.models import Base
from sec_server.deps import RulesDep, UserDep

router = APIRouter(tags=["approvals"])


class ApprovalRuleRow(Base):
    """一条「已记住」的审批规则。

    `args_key` 为空 = 整个工具放行；非空 = 只放行完全相同的参数（见 `approvals.py`）。
    """

    __tablename__ = "approval_rules"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(100), index=True)
    agent_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    tool_name: Mapped[str] = mapped_column(String(255))
    args_key: Mapped[str] = mapped_column(String(2000), default="")
    created_at: Mapped[float] = mapped_column(default=0.0)


class RuleOut(BaseModel):
    id: str
    tool_name: str
    agent_id: str | None
    scope: Literal["tool", "exact"]
    arguments: dict[str, Any] | None = None
    """`exact` 规则放行的那一组参数（按 key 排序）。

    从 `args_key` 反解出来 —— 它本来就是 `json.dumps(arguments, sort_keys=True)`，
    直接给前端罗列，不用再存一份。`scope="tool"` 时为 `None`（任意参数都放行）。"""
    created_at: float


class RememberBody(BaseModel):
    tool_name: str
    arguments: dict[str, Any]
    scope: Literal["tool", "exact"] = "tool"
    agent_id: str | None = None


def _to_out(rule) -> RuleOut:  # noqa: ANN001
    arguments: dict[str, Any] | None = None
    if rule.args_key:
        try:
            parsed = json.loads(rule.args_key)
            if isinstance(parsed, dict):
                arguments = parsed
        except ValueError:
            # 老数据/被截断的指纹 → 当成「有参数但解析不了」，别整个接口 500
            arguments = {"__raw__": rule.args_key}
    return RuleOut(
        id=rule.id,
        tool_name=rule.tool_name,
        agent_id=rule.agent_id,
        scope="tool" if not rule.args_key else "exact",
        arguments=arguments,
        created_at=rule.created_at,
    )


@router.get("/approval-rules")
async def list_rules(rules: RulesDep, user_id: UserDep) -> dict[str, list[RuleOut]]:
    return {"items": [_to_out(rule) for rule in rules.list_for(user_id)]}


@router.post("/approval-rules", status_code=status.HTTP_201_CREATED)
async def remember_rule(body: RememberBody, rules: RulesDep, user_id: UserDep) -> RuleOut:
    rule = await rules.remember(
        user_id=user_id,
        tool_name=body.tool_name,
        arguments=body.arguments,
        scope=body.scope,
        agent_id=body.agent_id,
    )
    return _to_out(rule)


@router.delete("/approval-rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def forget_rule(rule_id: str, rules: RulesDep, user_id: UserDep) -> Response:
    if not any(rule.id == rule_id for rule in rules.list_for(user_id)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"rule not found: {rule_id}")
    await rules.forget(rule_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
