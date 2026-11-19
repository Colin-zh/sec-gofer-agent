"""护栏配置的持久化 + 运行时装配。

## 为什么单独一个 store

`Guardrails` 是**运行时对象**（`register(bus)` 之后才生效），而用户想配的是
「哪些 validator 开着、参数是多少」。两者之间需要一层「配置 → 装配」。

这张表存配置，`_setup()` 在每次建 bus 时把它装配成 `Guardrails`。

## 关键决策

### ① `ToolCallApproval` 不可关

它是审批链的核心（每个危险工具调用都要过它）。配置里没有它，`Guardrails()`
也会自动带上 —— UI 里显示成「内置 · 不可关闭」，避免用户以为自己关掉了审批。

### ② 装配是同步的

`bus_setup` 是同步回调（在 `RunManager.bus_for` 里调）。所以 store 要像
`ApprovalRuleStore` 一样维护**内存索引**，`load()` 时读一次库。

### ③ 参数值原样透传

不做类型校验：validator 自己的 `validate()` 签名就是契约，传错了它会在
运行时抛 `TypeError`。在这里再校验一遍等于把 33 个 validator 的规则抄一遍。

**代价**：用户填错类型要等到真正跑一轮才报错。收益：加一个 validator 不用
改这里。
"""

from __future__ import annotations

import json
import logging
import time
import weakref
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Boolean, Float, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

from sec.guardrails.api import Guardrails, ValidatorConfig
from sec.guardrails.registry import (
    ACTION_DOCS,
    EVENT_DOCS,
    ValidatorSpec,
    describe_validators,
)
from sec.storage.models import Base

logger = logging.getLogger(__name__)

__all__ = ["GuardrailInstanceRow", "GuardrailStore"]

#: 不可关闭的内置项（`Guardrails()` 会自动带；这里只用于 UI 展示）
BUILTIN_LOCKED = ("ToolCallApproval",)


class GuardrailInstanceRow(Base):
    """一条护栏**实例**配置。

    同一个 validator 可以有多条（`BanList@1` / `BanList@2`），因为：
    - 同一规则要挂在不同**阶段**（`input` 松一点、`message_end` 严一点）
    - 或者同一阶段要两套**不同参数**（两个禁词表）

    `id` 是 `实例id`（`BanList#1`），`validator` 才是类名。旧表 `guardrails`
    （主键是 validator 名）**不再读写** —— 改主键只能重建表，而新表更干净。
    """

    __tablename__ = "guardrail_instances"

    id: Mapped[str] = mapped_column(String(200), primary_key=True)
    """`{user_id}@{validator}@{n}` —— 主键自带用户，天然隔离。"""
    validator: Mapped[str] = mapped_column(String(100), index=True)
    user_id: Mapped[str] = mapped_column(String(64), default="local", index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    on_json: Mapped[str] = mapped_column(Text, default="[]")
    """挂载点（JSON 数组）。空 = 用 validator 的类默认。"""
    on_fail: Mapped[str] = mapped_column(String(20), default="")
    """失败动作覆盖。空 = 用类默认。"""
    params_json: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[float] = mapped_column(Float, default=0.0)


@dataclass(slots=True)
class Instance:
    """一个护栏实例（内存表示）。"""

    id: str
    """`{user_id}@{validator}@{n}`（`local@BanList@1`）—— **全局唯一**。

    带 `user_id` 前缀是因为护栏是 per-user 的：两个用户各有一份 `BanList@1`
    也不冲突，`@` 在 URL path 里是安全字符（`#` 会被当 fragment）。"""
    validator: str
    user_id: str = "local"
    enabled: bool = False
    on: tuple[str, ...] = ()
    on_fail: str = ""
    params: dict[str, Any] = field(default_factory=dict)


def _clean_params(params: dict[str, Any]) -> dict[str, Any]:
    """清洗参数里的列表：去首尾空格、丢空串。

    **必须做**：`ProfanityFree` / `BanList` 拿到的 list 会直接 `set(...)` 后做
    `word in text` 判断 —— 一旦混进空字符串，`"" in text` 永远为真，**所有文本
    都会被判定命中并替换成 `***`**（API 直调很容易传进 `["a", "", " "]`）。
    """
    out: dict[str, Any] = {}
    for key, value in params.items():
        if isinstance(value, list):
            cleaned = [str(item).strip() for item in value]
            out[key] = [item for item in cleaned if item]
        else:
            out[key] = value
    return out


class GuardrailStore:
    """护栏实例配置（内存索引 + 落库）。

    ## 「实例」不是「validator」

    同一个 validator 可以有多条实例（`BanList@1` / `BanList@2`），各自带不同的
    `on`（挂载点）/ `on_fail` / 参数。SDK 的 `ValidatorConfig` 本来就支持
    per-instance 覆盖，所以这是纯存储层的事。

    ## 默认实例

    `GET /guardrails` 里每个 validator **至少有一条**实例（未启用）——
    前端拿到的就是「34 个 validator × 各自实例」，不用自己补空壳。
    用户点「再加一个」才出现 `@2`。
    """

    def __init__(self, database: Any = None) -> None:
        self._db = database
        self._instances: dict[str, Instance] = {}
        self._counts: dict[str, int] = {}
        #: `user_id → 该用户的 Guardrails`（弱引用，会话删了就自动掉）。
        #: **必须按用户分组** —— 护栏 per-user 后，改 local 的配置不能动 Howl 的。
        self._live: dict[str, weakref.WeakSet[Guardrails]] = {}
        self._specs: dict[str, ValidatorSpec] = {spec.name: spec for spec in describe_validators()}
        # **不预铺空壳**：33 个 validator 全铺开是噪音，用户只关心自己开的那些。
        # 列表默认只有 `ToolCallApproval`（内置锁定）+ 用户点「新建护栏」创建的。

    @property
    def specs(self) -> dict[str, ValidatorSpec]:
        return self._specs

    # ── 加载 ──

    async def load(self) -> None:
        if self._db is None:
            return
        try:
            async with self._db.session() as session:
                rows = (await session.execute(select(GuardrailInstanceRow))).scalars().all()
        except Exception:  # noqa: BLE001 — 缺表 = 没有配置
            return
        for row in rows:
            if row.validator not in self._specs:
                continue
            self._instances[row.id] = Instance(
                id=row.id,
                validator=row.validator,
                user_id=getattr(row, "user_id", "local") or "local",
                enabled=row.enabled,
                on=tuple(json.loads(row.on_json or "[]")),
                on_fail=row.on_fail or "",
                params=json.loads(row.params_json or "{}"),
            )

    # ── 写 ──

    async def create(self, validator: str, user_id: str = "local") -> Instance:
        """给某个 validator 再加一个实例（`{user}@{validator}@{n}` 自增）。"""
        if validator not in self._specs:
            raise KeyError(validator)
        seq = 1
        while f"{user_id}@{validator}@{seq}" in self._instances:
            seq += 1
        spec = self._specs[validator]
        instance = Instance(
            id=f"{user_id}@{validator}@{seq}",
            validator=validator,
            user_id=user_id,
            on=tuple(spec.on),
            on_fail=spec.on_fail,
        )
        self._instances[instance.id] = instance
        await self._persist(instance)
        self.refresh_live()
        return instance

    async def update(
        self,
        instance_id: str,
        *,
        enabled: bool | None = None,
        on: tuple[str, ...] | None = None,
        on_fail: str | None = None,
        params: dict[str, Any] | None = None,
    ) -> Instance:
        instance = self._instances.get(instance_id)
        if instance is None:
            raise KeyError(instance_id)
        if instance.validator in BUILTIN_LOCKED and enabled is False:
            raise ValueError(f"{instance.validator} 是审批链的核心，不能关闭")
        if enabled is not None:
            instance.enabled = enabled
        if on is not None:
            instance.on = tuple(dict.fromkeys(name for name in on if name))
        if on_fail is not None:
            instance.on_fail = on_fail
        if params is not None:
            instance.params = _clean_params(params)
        await self._persist(instance)
        self.refresh_live()
        return instance

    async def delete(self, instance_id: str) -> None:
        """删实例。除了内置锁定的 `ToolCallApproval@0`（本来就不在字典里），都可删。"""
        instance = self._instances.pop(instance_id, None)
        if instance is None:
            raise KeyError(instance_id)
        if self._db is not None:
            async with self._db.session() as session:
                row = await session.get(GuardrailInstanceRow, instance_id)
                if row is not None:
                    await session.delete(row)
                    await session.commit()
        self.refresh_live()

    async def _persist(self, instance: Instance) -> None:
        if self._db is None:
            return
        async with self._db.session() as session:
            row = await session.get(GuardrailInstanceRow, instance.id)
            if row is None:
                session.add(
                    GuardrailInstanceRow(
                        id=instance.id,
                        validator=instance.validator,
                        user_id=instance.user_id,
                        enabled=instance.enabled,
                        on_json=json.dumps(list(instance.on), ensure_ascii=False),
                        on_fail=instance.on_fail,
                        params_json=json.dumps(instance.params, ensure_ascii=False),
                        updated_at=time.time(),
                    )
                )
            else:
                row.enabled = instance.enabled
                row.on_json = json.dumps(list(instance.on), ensure_ascii=False)
                row.on_fail = instance.on_fail
                row.params_json = json.dumps(instance.params, ensure_ascii=False)
                row.updated_at = time.time()
            await session.commit()

    # ── 计数 ──

    def count_trigger(self, validator: str, action: str = "", instance_id: str = "") -> None:
        """按**实例**计数（`BanList@2`）。没有 instance_id 时退回按 validator 计。

        SDK 直调 `Guardrails` 时没有实例概念（事件里 `instance_id` 为空），
        那种场景按 validator 聚合已经够用。
        """
        key = instance_id or validator
        self._counts[key] = self._counts.get(key, 0) + 1
        if instance_id:
            # 同时累加 validator 总数（UI 上按实例看，汇总时看这个）
            self._counts[validator] = self._counts.get(validator, 0) + 1

    @property
    def counts(self) -> dict[str, int]:
        return dict(self._counts)

    # ── 装配 ──

    def configs(self, user_id: str = "local") -> tuple[ValidatorConfig, ...]:
        """该用户**已启用**的实例 → `Guardrails.from_config` 的输入。"""
        out: list[ValidatorConfig] = []
        for instance in self._instances.values():
            if not instance.enabled or instance.user_id != user_id:
                continue
            out.append(
                ValidatorConfig(
                    validator=instance.validator,
                    on=instance.on or None,
                    on_fail=(instance.on_fail or None),  # type: ignore[arg-type]
                    params=instance.params,
                    # 遥测用：`guardrail_triggered` 事件靠它区分实例
                    instance_id=instance.id,
                )
            )
        return tuple(out)

    def build(self, provider: Any = None, policy: Any = None, user_id: str = "local") -> Guardrails:
        """建一个 `Guardrails` 并**登记**，改配置时能就地热更新。

        会话级 bus 是常驻的（WS 连接时建），所以改完配置不能等重连 ——
        `refresh_live()` 会把这些实例逐个 `rebuild()`。
        """
        guard = Guardrails.from_config(self.configs(user_id), llm_provider=provider, policy=policy)
        self._live.setdefault(user_id, weakref.WeakSet()).add(guard)
        return guard

    def refresh_live(self, user_id: str | None = None) -> int:
        """把新配置推给活着的 `Guardrails`（下一个 run 立刻生效）。

        `user_id=None` 刷全部用户；指定时只刷该用户 —— per-user 之后
        改 local 的护栏不该重建 Howl 的。
        """
        count = 0
        targets = [user_id] if user_id is not None else list(self._live)
        for uid in targets:
            bucket = self._live.get(uid)
            if not bucket:
                continue
            configs = self.configs(uid)
            for guard in list(bucket):
                guard.rebuild(configs)
                count += 1
        return count

    # ── 查询（UI 用）──

    def as_specs(self) -> list[dict[str, Any]]:
        """**可新建**的 validator 清单（选择器用，不含已创建实例）。

        列表默认是空的，用户点「新建护栏」从这里挑一个 → `POST /guardrails`。
        """
        return [
            {
                "validator": spec.name,
                "title": spec.title,
                "summary": spec.summary,
                "is_llm": spec.is_llm,
                "on": list(spec.on),
                "param_count": len(spec.params),
            }
            for spec in sorted(self._specs.values(), key=lambda item: item.title)
        ]

    def as_items(self, user_id: str = "local") -> list[dict[str, Any]]:
        """**该用户**的实例列表（含「+ 新建」需要的 validator 元信息）。"""
        items: list[dict[str, Any]] = [
            {
                "id": f"{user_id}@ToolCallApproval@0",
                "validator": "ToolCallApproval",
                "title": "工具调用审批",
                "summary": "危险工具调用要人工批准；「批准并记住」的规则直接放行。",
                "on": ["tool_call"],
                "on_fail": "reject",
                "is_llm": False,
                "locked": True,
                "enabled": True,
                "values": {},
                "params": [],
                "triggers": self._counts.get("ToolCallApproval", 0),
                "available_on": ["tool_call"],
                "event_docs": dict(EVENT_DOCS),
                "action_docs": dict(ACTION_DOCS),
                "prompt_preview": "",
            }
        ]
        for instance in sorted(
            (item for item in self._instances.values() if item.user_id == user_id),
            key=lambda item: (item.validator, item.id),
        ):
            spec = self._specs[instance.validator]
            items.append(
                {
                    "id": instance.id,
                    "validator": instance.validator,
                    "title": spec.title,
                    "summary": spec.summary,
                    "on": list(instance.on),
                    "on_fail": instance.on_fail or spec.on_fail,
                    "is_llm": spec.is_llm,
                    "locked": instance.validator in BUILTIN_LOCKED,
                    "enabled": instance.enabled,
                    "values": instance.params,
                    "triggers": self._counts.get(
                        instance.id, self._counts.get(instance.validator, 0)
                    ),
                    "params": [
                        {
                            "name": param.name,
                            "type": param.type,
                            "required": param.required,
                            "description": param.description,
                            "default": param.default,
                            "example": param.example,
                        }
                        for param in spec.params
                    ],
                    "available_on": self._available_on(instance.validator),
                    "event_docs": {k: v for k, v in EVENT_DOCS.items()},
                    "action_docs": dict(ACTION_DOCS),
                    "prompt_preview": spec.prompt_preview,
                }
            )
        return items

    def _available_on(self, validator: str) -> list[str]:
        """这个 validator **可以**挂哪些事件（给前端的多选框用）。

        SDK 只声明了类默认的 `on`，没声明「全部可选点」。这里退回一份事件清单，
        让用户能改挂载点（B 场景的核心）。
        """
        from sec.runtime.hooks import Event

        spec = self._specs[validator]
        candidates = [
            Event.INPUT,
            Event.BEFORE_PROVIDER_REQUEST,
            Event.MESSAGE_END,
            Event.TOOL_CALL,
            Event.TOOL_RESULT,
        ]
        return sorted(set(candidates) | set(spec.on))
