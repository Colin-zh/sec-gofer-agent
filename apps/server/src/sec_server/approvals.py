"""「批准并记住」：让危险工具在**用户明确授权后**不再逐次审批。

设计见 `docs/notes/SecGoferServer/feedback.md` 的相邻章节（审批规则）。

## 为什么不是 `ExecutionRules`

SDK 的 `ExecutionRules` 是**给人/模型读的 Markdown**（`rules/*.md`），不能机读。
真正决定「放不放行」的是 `ApprovalPolicy.evaluate()`（同步、纯函数）。

所以我们自己实现一个 `ApprovalPolicy` 装饰器：内存里查「已记住的规则」，
命中就 `allow`，否则委托给 `ReadOnlyApprovalPolicy`。

## 为什么规则缓存要在内存

`ApprovalPolicy.evaluate()` 是**同步**方法，不能在里面 await 数据库。
所以：启动时全量载入 → 变更时同时写 DB 和内存 → `evaluate` 只查内存。
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from sec.guardrails import ApprovalPolicy, PolicyDecision, ReadOnlyApprovalPolicy
from sec.tools.tool import ToolAnnotations
from sec.utils.id import new_id
from sec.utils.logging import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ApprovalRule:
    """一条「已记住」的规则。

    `args_key` 为空 = **整个工具**放行（粗粒度）；非空 = 只放行完全相同的参数。
    """

    id: str
    user_id: str
    tool_name: str
    args_key: str
    agent_id: str | None = None
    created_at: float = 0.0

    def matches(self, tool_name: str, arguments: dict, agent_id: str | None) -> bool:
        if self.tool_name != tool_name:
            return False
        if self.agent_id is not None and self.agent_id != agent_id:
            return False
        if not self.args_key:
            return True  # 工具级放行
        return self.args_key == args_fingerprint(arguments)


def args_fingerprint(arguments: dict) -> str:
    """参数指纹：按键排序的 JSON（稳定、可读、够用来做精确匹配）。"""
    import json

    return json.dumps(arguments, ensure_ascii=False, sort_keys=True, default=str)


class ApprovalRuleStore:
    """内存索引 + 落库。`evaluate()` 只读内存，所以这里是唯一写入口。"""

    def __init__(self, database=None) -> None:  # noqa: ANN001
        self._database = database
        self._rules: dict[str, list[ApprovalRule]] = {}  # user_id -> rules

    async def load(self) -> None:
        """启动时全量载入（按 user_id 分组）。"""
        if self._database is None:
            return
        from sqlalchemy import select

        from sec_server.api.approval_rules import ApprovalRuleRow

        async with self._database.session() as session:
            rows = (await session.execute(select(ApprovalRuleRow))).scalars()
            self._rules.clear()
            for row in rows:
                self._rules.setdefault(row.user_id, []).append(
                    ApprovalRule(
                        id=row.id,
                        user_id=row.user_id,
                        tool_name=row.tool_name,
                        args_key=row.args_key,
                        agent_id=row.agent_id,
                        created_at=row.created_at,
                    )
                )
        total = sum(len(rules) for rules in self._rules.values())
        logger.info("approval rules loaded", extra={"count": total})

    async def remember(
        self,
        *,
        user_id: str,
        tool_name: str,
        arguments: dict,
        scope: str = "tool",
        agent_id: str | None = None,
    ) -> ApprovalRule:
        """`scope="tool"` 整个工具放行；`scope="exact"` 只放行这次参数。"""
        if scope not in {"tool", "exact"}:
            raise ValueError(f"unsupported scope: {scope!r}")
        rule = ApprovalRule(
            id=new_id(),
            user_id=user_id,
            tool_name=tool_name,
            args_key="" if scope == "tool" else args_fingerprint(arguments),
            agent_id=agent_id,
            created_at=time.time(),
        )
        self._rules.setdefault(user_id, []).append(rule)  # 先写内存，立即生效

        if self._database is not None:
            from sec_server.api.approval_rules import ApprovalRuleRow

            async with self._database.session() as session:
                session.add(
                    ApprovalRuleRow(
                        id=rule.id,
                        user_id=rule.user_id,
                        tool_name=rule.tool_name,
                        args_key=rule.args_key,
                        agent_id=rule.agent_id,
                        created_at=rule.created_at,
                    )
                )
                await session.commit()
        return rule

    async def forget(self, rule_id: str) -> bool:
        for rules in self._rules.values():
            for index, rule in enumerate(rules):
                if rule.id == rule_id:
                    rules.pop(index)
                    if self._database is not None:
                        from sqlalchemy import delete

                        from sec_server.api.approval_rules import ApprovalRuleRow

                        async with self._database.session() as session:
                            await session.execute(
                                delete(ApprovalRuleRow).where(ApprovalRuleRow.id == rule_id)
                            )
                            await session.commit()
                    return True
        return False

    def list_for(self, user_id: str) -> tuple[ApprovalRule, ...]:
        return tuple(self._rules.get(user_id, ()))

    def find(
        self, user_id: str, tool_name: str, arguments: dict, agent_id: str | None
    ) -> ApprovalRule | None:
        for rule in self._rules.get(user_id, ()):
            if rule.matches(tool_name, arguments, agent_id):
                return rule
        return None


class RememberedApprovalPolicy:
    """`ApprovalPolicy` 装饰器：先查已记住的规则，命中 `allow`，否则交回基础策略。

    **必须同步**（`ApprovalPolicy.evaluate` 是同步方法）→ 只查内存。
    """

    def __init__(
        self,
        base: ApprovalPolicy | None = None,
        *,
        rules: ApprovalRuleStore,
        user_id: str = "local",
        agent_id: str | None = None,
    ) -> None:
        self._base = base or ReadOnlyApprovalPolicy()
        self._rules = rules
        self._user_id = user_id
        self._agent_id = agent_id

    def evaluate(
        self,
        tool_name: str,
        arguments: dict,
        annotations: ToolAnnotations | None,
    ) -> PolicyDecision:
        hit = self._rules.find(self._user_id, tool_name, arguments, self._agent_id)
        if hit is not None:
            return PolicyDecision(action="allow", reason=f"记住的规则 {hit.id[:8]}")
        return self._base.evaluate(tool_name, arguments, annotations)
