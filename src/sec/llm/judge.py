"""Judge 协议 + LLMJudge + JevJudge：统一结构化判定后端。

- `Judge`：`noul`/`score`/`choice`/`decide` 四个操作（与 Jev 原语对齐）。
- `LLMJudge`：把 `ModelProvider` 包装成 Judge（state+questions → prompt → JSON → answers）。
- `JevJudge`：把 `JevClient` 包装成 Judge（原生 state+questions → answers）。

供 evaluation 指标与 guardrails 等需要「结构化判定」的层共用，均可切 LLM / Jev。

设计文档：docs/notes/SecGoferAgent/evaluation/jev-judge.md
"""

from __future__ import annotations

import json
import re
import typing as t
from typing import Protocol

from sec.llm.base import ModelProvider
from sec.llm.calls import CallKind, call_kind
from sec.llm.jev import JevClient
from sec.messages.message import Message
from sec.prompt import parse_json

if t.TYPE_CHECKING:
    from sec.config.settings import Settings

__all__ = ["Judge", "JevJudge", "LLMJudge"]


class Judge(Protocol):
    """统一判定后端：把结构化判定（state + questions）翻译成结构化答案。"""

    async def noul(self, state: t.Any, instructions: str, *, criteria: dict | None = None) -> float:
        """yes/no → P(yes) ∈ [0,1]（LLM 为 0/1，Jev 为标定概率）。"""
        ...

    async def score(self, state: t.Any, instructions: str, *, levels: list[str]) -> float:
        """有序分级（2~10 级）→ 概率加权位置（0 基）。"""
        ...

    async def choice(self, state: t.Any, instructions: str, *, options: dict[str, str]) -> str:
        """N 选 1 → 选中项。"""
        ...

    async def decide(self, state: t.Any, questions: dict[str, dict]) -> dict:
        """批量：同一 state 对多个 question 打分，返回 `answers` dict（Jev 形状）。"""
        ...


class LLMJudge:
    """把 LLM（`ModelProvider`）包装成 Judge。"""

    def __init__(self, provider: ModelProvider, *, kind: str = CallKind.CHAT) -> None:
        self.provider = provider
        self.kind = kind

    async def _ask(self, prompt: str) -> str:
        with call_kind(self.kind):
            response = await self.provider.complete([Message.user(prompt)])
        return response.text or ""

    async def noul(self, state: t.Any, instructions: str, *, criteria: dict | None = None) -> float:
        crit = ""
        if criteria:
            crit = "；".join(f"{k}：{v}" for k, v in criteria.items())
            crit = f"\n判定标准：{crit}"
        prompt = (
            f"{instructions}{crit}\n\n"
            f"输入 state（JSON）：\n{json.dumps(state, ensure_ascii=False)}\n\n"
            "只回答 YES 或 NO。"
        )
        text = await self._ask(prompt)
        return 1.0 if text.strip().upper().startswith("YES") else 0.0

    async def score(self, state: t.Any, instructions: str, *, levels: list[str]) -> float:
        opts = "\n".join(f"{i}. {level}" for i, level in enumerate(levels))
        prompt = (
            f"{instructions}\n\n"
            f"输入 state（JSON）：\n{json.dumps(state, ensure_ascii=False)}\n\n"
            f"等级：\n{opts}\n\n只输出等级序号（0~{len(levels) - 1} 的整数）。"
        )
        text = await self._ask(prompt)
        return float(_extract_int(text))

    async def choice(self, state: t.Any, instructions: str, *, options: dict[str, str]) -> str:
        opts = "\n".join(f"- {k}: {v}" for k, v in options.items())
        prompt = (
            f"{instructions}\n\n"
            f"输入 state（JSON）：\n{json.dumps(state, ensure_ascii=False)}\n\n"
            f"选项：\n{opts}\n\n只输出选项名。"
        )
        text = await self._ask(prompt)
        return text.strip().strip("\"'`")

    async def decide(self, state: t.Any, questions: dict[str, dict]) -> dict:
        qs = "\n".join(
            f"- {name}（type={q['type']}）：{q['instructions']}" for name, q in questions.items()
        )
        prompt = (
            f"输入 state（JSON）：\n{json.dumps(state, ensure_ascii=False)}\n\n"
            f"问题：\n{qs}\n\n"
            '对每个问题给出答案，只输出一个 JSON 对象：{"<问题名>": <答案>}。'
            "noul 用 0/1，score 用等级序号，choice 用选项名。"
        )
        text = await self._ask(prompt)
        data = parse_json(text)
        if data is None:
            raise ValueError("LLMJudge.decide 输出无法解析")
        answers: dict[str, dict] = {}
        for name, q in questions.items():
            kind = q["type"]
            raw = data.get(name)
            if kind == "noul":
                answers[name] = {"type": "noul", "noul": float(bool(raw))}
            elif kind == "score":
                answers[name] = {"type": "score", "score": float(raw if raw is not None else 0)}
            elif kind == "choice":
                answers[name] = {"type": "choice", "choice": str(raw)}
        return answers


class JevJudge:
    """把 `JevClient` 包装成 Judge。"""

    def __init__(self, jev: JevClient) -> None:
        self.jev = jev

    async def decide(self, state: t.Any, questions: dict[str, dict]) -> dict:
        """一次请求：同一 state 对多个 question 打分，返回 `answers` dict。"""
        result = await self.jev.predict(state=state, questions=questions)
        return result["answers"]

    async def noul(
        self,
        state: t.Any,
        instructions: str,
        *,
        criteria: dict[str, str] | None = None,
    ) -> float:
        """yes/no → P(yes) ∈ [0,1]。"""
        q: dict[str, t.Any] = {"type": "noul", "instructions": instructions}
        if criteria is not None:
            q["criteria"] = criteria
        answers = await self.decide(state, {"q": q})
        return float(answers["q"]["noul"])

    async def score(
        self,
        state: t.Any,
        instructions: str,
        *,
        levels: list[str],
    ) -> float:
        """有序分级（2~10 级）→ 概率加权位置（0 基）。"""
        q = {"type": "score", "instructions": instructions, "criteria": levels}
        answers = await self.decide(state, {"q": q})
        return float(answers["q"]["score"])

    async def choice(
        self,
        state: t.Any,
        instructions: str,
        *,
        options: dict[str, str],
    ) -> str:
        """N 选 1 → 选中项。"""
        q = {"type": "choice", "instructions": instructions, "criteria": options}
        answers = await self.decide(state, {"q": q})
        return str(answers["q"]["choice"])


def _extract_int(text: str) -> int:
    match = re.search(r"-?\d+", text)
    return int(match.group(0)) if match else 0


@t.overload
def resolve_judge(
    settings: Settings | None,
    provider: ModelProvider,
    *,
    kind: str = CallKind.CHAT,
) -> Judge: ...


@t.overload
def resolve_judge(
    settings: Settings | None,
    provider: None,
    *,
    kind: str = CallKind.CHAT,
) -> Judge | None: ...


def resolve_judge(
    settings: Settings | None,
    provider: ModelProvider | None,
    *,
    kind: str = CallKind.CHAT,
) -> Judge | None:
    """按 .env 配置选 judge：有 `JEV_BASE_URL` 用 Jev，否则用 LLM（需 provider）。

    返回 None 表示两者都未配置。
    """
    if settings is not None and settings.jev_base_url:
        return JevJudge(JevClient.from_settings(settings))
    if provider is not None:
        return LLMJudge(provider, kind=kind)
    return None
