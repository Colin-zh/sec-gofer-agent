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
from typing import Literal, Protocol

from sec.llm.base import ModelProvider
from sec.llm.calls import CallKind, call_kind
from sec.llm.jev import JevClient
from sec.llm.providers import resolve_provider
from sec.messages.message import Message
from sec.prompt import parse_json
from sec.utils.meter import add_usage, cached_response

if t.TYPE_CHECKING:
    from sec.config.settings import Settings

__all__ = [
    "EvalModeName",
    "SUPPORTED_EVAL_MODES",
    "SystemOneProvider",
    "judge_and_provider",
    "FallbackJudge",
    "Judge",
    "JevJudge",
    "LLMJudge",
    "resolve_judge",
]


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
        # 命中缓存没有真实调用：即便某个后端漏清 usage，也不该计进花费
        add_usage(None if cached_response(response) else getattr(response, "usage", None))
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
        verdict = _parse_yes_no(text)
        if verdict is None:
            # 以前这里静默返回 0.0——「模型没按格式答」会被读成「判定为否」
            raise ValueError(f"判定输出不是 YES/NO：{_clip_text(text)!r}")
        return verdict

    async def score(self, state: t.Any, instructions: str, *, levels: list[str]) -> float:
        opts = "\n".join(f"{i}. {level}" for i, level in enumerate(levels))
        prompt = (
            f"{instructions}\n\n"
            f"输入 state（JSON）：\n{json.dumps(state, ensure_ascii=False)}\n\n"
            f"等级：\n{opts}\n\n只输出等级序号（0~{len(levels) - 1} 的整数）。"
        )
        text = await self._ask(prompt)
        level = _extract_int(text)
        if level is None:
            raise ValueError(f"打分输出里没有等级序号：{_clip_text(text)!r}")
        return float(min(max(level, 0), len(levels) - 1))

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
        missing = [name for name in questions if name not in data]
        if missing:
            # 缺答案 ≠ 答「否」：以前 `data.get(name)` 取到 None，noul 静默变 0
            raise ValueError(f"LLMJudge.decide 缺少这些问题的答案：{missing}")
        for name, q in questions.items():
            kind = q["type"]
            raw = data[name]
            if kind == "noul":
                answers[name] = {"type": "noul", "noul": 1.0 if raw else 0.0}
            elif kind == "score":
                level = _extract_int(str(raw))
                if level is None:
                    raise ValueError(f"decide 的第 {name} 个答案不是等级序号：{raw!r}")
                answers[name] = {"type": "score", "score": float(level)}
            elif kind == "choice":
                if raw is None:
                    raise ValueError(f"decide 的第 {name} 个问题没有选项答案")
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


class FallbackJudge:
    """`primary` 失败时回落 `backup`（对应 deepeval 的 `system_one_fallback_reason`）。

    **只在 `hybrid` 模式下用**：那时 LLM 本来就在用，Jev 挂了交给 LLM 是免费的。
    `system_one` 模式**不该**包它——用户明确要 Jev，报错就是报错。

    | 参数 | 作用 |
    | --- | --- |
    | `primary` | 首选（通常是 `JevJudge`） |
    | `backup` | 回落（通常是 `LLMJudge`） |
    | `allow_fallback` | `False` → 直接抛（等价于 `system_one` 语义） |

    回落时会在返回的答案里留 `fallback_reason`（`decide` 的结果里），便于事后统计。
    """

    def __init__(self, primary: Judge, backup: Judge, *, allow_fallback: bool = True) -> None:
        self.primary = primary
        self.backup = backup
        self.allow_fallback = allow_fallback
        self.fallbacks = 0
        self.last_reason = ""

    async def _call(self, method: str, *args: t.Any, **kwargs: t.Any) -> t.Any:
        try:
            return await getattr(self.primary, method)(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 — 任何失败都可回落
            if not self.allow_fallback:
                raise
            self.fallbacks += 1
            self.last_reason = f"{type(exc).__name__}: {exc}"
            return await getattr(self.backup, method)(*args, **kwargs)

    async def noul(self, state, instructions, *, criteria=None) -> float:  # noqa: ANN001
        return await self._call("noul", state, instructions, criteria=criteria)

    async def score(self, state, instructions, *, levels) -> float:  # noqa: ANN001
        return await self._call("score", state, instructions, levels=levels)

    async def choice(self, state, instructions, *, options) -> str:  # noqa: ANN001
        return await self._call("choice", state, instructions, options=options)

    async def decide(self, state, questions):  # noqa: ANN001
        return await self._call("decide", state, questions)


EvalModeName = Literal["llm", "hybrid", "system_one"]
SystemOneProvider = Judge | JevClient
"""`system_one_provider=` 接受的类型：已包装的 judge，或裸 Jev 客户端。"""
SUPPORTED_EVAL_MODES: tuple[str, ...] = ("llm", "hybrid", "system_one")


def resolve_judge(
    settings: Settings | None,
    llm_provider: ModelProvider | None = None,
    *,
    system_one_provider: Judge | JevClient | None = None,
    eval_mode: EvalModeName | None = None,
    kind: str = CallKind.CHAT,
) -> Judge:
    """选判定后端 —— deepeval `initialize_model` + `initialize_system_one_provider` 的合并版。

    各指标/分类器只需要转发三个参数，不再暴露 `judge=`：

    | 参数 | deepeval 对应 | 作用 |
    | --- | --- | --- |
    | `provider` | `model` | LLM；`None` 时由调用方从 `current_settings()` 现造 |
    | `system_one_provider` | `system_one_provider` | 具体的 Jev（`JevJudge` 或裸 `JevClient`）；
      `None` 时按 `settings.jev_base_url` 现造 |
    | `eval_mode` | `eval_mode` | `llm`（默认）/ `hybrid` / `system_one` |

    | 档 | 判定由谁做 | Jev 运行期失败 |
    | --- | --- | --- |
    | `llm` | LLM | — |
    | `hybrid` | **Jev** | **回落 LLM**（`FallbackJudge`） |
    | `system_one` | **纯 Jev** | **不回落，直接抛** |

    默认恒为 `llm`（deepeval `DEFAULT_EVAL_MODE` 同款）：配了 `JEV_BASE_URL` 也**不会**自动走 Jev，
    必须显式 `eval_mode="hybrid"` / `"system_one"`。
    """
    if eval_mode is None:
        # 显式给了 Jev 实例 → 意图明确就是走 Jev（省掉一个必须重复写的参数）
        mode: EvalModeName = "system_one" if system_one_provider is not None else "llm"
    else:
        mode = eval_mode
    if mode not in SUPPORTED_EVAL_MODES:
        raise ValueError(f"不支持的 eval_mode {mode!r}；可选：{', '.join(SUPPORTED_EVAL_MODES)}")

    if mode == "llm":
        # 只走 LLM 时**不要**顺手建 Jev（否则每次构造都白建一个 httpx 连接池）
        return LLMJudge(llm_provider or resolve_provider(settings), kind=kind)
    jev = _as_jev_judge(system_one_provider, settings)
    if jev is None:
        if mode == "system_one":
            raise ValueError(
                "eval_mode='system_one' 需要 Jev：传 system_one_provider=，或配置 JEV_BASE_URL"
            )
        from sec.utils.logging import get_logger

        get_logger(__name__).warning(
            "eval_mode='hybrid' 但没有可用的 Jev；本次退化为纯 LLM（判定点没走 Jev）"
        )
        return LLMJudge(llm_provider or resolve_provider(settings), kind=kind)

    if mode == "system_one":
        return jev
    if llm_provider is None:
        return jev
    return FallbackJudge(jev, LLMJudge(llm_provider, kind=kind))


def judge_and_provider(
    llm_provider: ModelProvider | None = None,
    *,
    system_one_provider: SystemOneProvider | None = None,
    eval_mode: EvalModeName | None = None,
    settings: Settings | None = None,
    kind: str = CallKind.CHAT,
) -> tuple[ModelProvider, Judge]:
    """指标/分类器构造器的一行式入口：`provider` 缺省时从 settings 现造。

    ```python
    self.provider, self.judge = judge_and_provider(
        provider, system_one_provider=system_one_provider, eval_mode=eval_mode,
        settings=settings, kind=CallKind.EVALUATION_JUDGE,
    )
    ```
    """
    resolved_provider = llm_provider or resolve_provider(settings)
    return resolved_provider, resolve_judge(
        settings,
        resolved_provider,
        system_one_provider=system_one_provider,
        eval_mode=eval_mode,
        kind=kind,
    )


def _as_jev_judge(
    system_one_provider: Judge | JevClient | None,
    settings: Settings | None,
) -> Judge | None:
    """`system_one_provider` 归一成 `JevJudge`（接受已包装的 judge 或裸 client）。"""
    if isinstance(system_one_provider, JevClient):
        return JevJudge(system_one_provider)
    if system_one_provider is not None:
        return system_one_provider
    if settings is None:
        # 与 provider 一致：没给 settings 就用当前生效的那份（env / `sec.configure()`）
        from sec.config import current_settings

        settings = current_settings()
    if settings.jev_base_url:
        return JevJudge(JevClient.from_settings(settings))
    return None


#: 前缀匹配（顺序有意义：`NO` 要在 `N` 前面）。中文只认「是 / 对 / 否」开头，
#: 故意**不收**「不」——「不错」是好评，会被误判成否。
_YES_PREFIX = ("YES", "TRUE", "Y", "T", "1", "是", "对")
_NO_PREFIX = ("NO", "FALSE", "N", "F", "0", "否")


def _parse_yes_no(text: str) -> float | None:
    """把 YES/NO 系输出解析成 1.0 / 0.0；认不出来返回 `None`（由调用方报错）。"""
    raw = text.strip()
    if not raw:
        return None
    upper = raw.upper()
    if upper.startswith(_YES_PREFIX):
        return 1.0
    if upper.startswith(_NO_PREFIX):
        return 0.0
    return None


def _clip_text(text: str, limit: int = 60) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[:limit] + "…"


def _extract_int(text: str) -> int | None:
    """抽出第一个整数；抽不到返回 `None`（以前返回 0，等于静默最低档）。"""
    match = re.search(r"-?\d+", text)
    return int(match.group(0)) if match else None
