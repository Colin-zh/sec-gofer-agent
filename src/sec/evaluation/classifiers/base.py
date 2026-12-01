"""`Classifier` 基类：闭合标签集上的单标签判定（与 `Metric` 并列的原语）。

| | `Metric` | `Classifier` |
| --- | --- | --- |
| 输出 | `value: float` | `label: str \\| None` |
| 通过判据 | 与 `threshold` 比 | `label == expected` |
| 判定标准 | `ascore` 里的 prompt | **`Label.description`** |
| 执行原语 | `judge.noul` / `judge.score` | `judge.choice`（N 选 1） |

**可直接实例化**（不写子类）：

```python
Classifier(
    judge=judge,
    name="refund_eligibility",
    labels=[Label("eligible", "明确说明可以退"), Label("ineligible", "明确说明不能退")],
    allow_none=True,
)
```

只有**动态 labels**（如 `ScopeAdherence` 依赖 `scope` 参数）才需要子类。
"""

from __future__ import annotations

import types
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from sec.evaluation.classifiers.result import NONE_LABEL, ClassificationResult, Label
from sec.prompt import parse_json

if TYPE_CHECKING:
    from sec.llm.judge import Judge

__all__ = ["Classifier"]

#: 判定规则：**逐句照搬** deepeval `ClassifierTemplate.classify_single_turn` 的 Rules 段
#: （`{{ labels }}` / `{{ test_case_content }}` / JSON 示例由 `judge.choice` 负责拼，
#: 所以这里只放规则本体；`{% if allow_none %}` 的两个变体拆成两份常量，避免 Jinja）。
_RULES_STRICT = (
    "规则：\n"
    "- 以每个标签的**描述**作为该标签的判定边界。给出了描述时，它就是权威口径。\n"
    "- 只选**恰好一个**标签，绝不返回多个。\n"
    "- 你必须从列出的标签中选一个，即使并不完全贴合。挑最接近的那个，并在理由中说明保留意见。\n"
    "- 只返回合法 JSON。**不要**包含任何额外的说明或文字。"
)

_RULES_ALLOW_NONE = (
    "规则：\n"
    "- 以每个标签的**描述**作为该标签的判定边界。给出了描述时，它就是权威口径。\n"
    "- 只选**恰好一个**标签，绝不返回多个。\n"
    "- 只有当**没有任何**标签贴合时才返回 `NONE`；不要用它来逃避硬判断。\n"
    "- 只返回合法 JSON。**不要**包含任何额外的说明或文字。"
)

#: 多轮追加一条（上游 `classify_multi_turn` 独有）
_RULE_MULTI_TURN = (
    "- 把整段对话当作一个整体来看，除非某个标签的描述另有说明，否则不要只看最后一轮。"
)


def _parse_choice(raw: str, options: dict[str, str]) -> tuple[str, str]:
    """把判官输出解析成 `(label, reason)`。

    两种形态都要吃：
    - **裸标签名**：`"in_scope"`（`LLMJudge.choice` 的既有格式）
    - **JSON 对象**：`{"label": "in_scope", "reason": "..."}`（上游 `ClassifierTemplate`
      的格式——提示词就是这么要求的，所以必须能解析，否则每次都是 error）
    """
    text = (raw or "").strip()
    data = parse_json(text)
    if isinstance(data, dict):
        label = str(data.get("label") or data.get("choice") or "").strip()
        reason = str(data.get("reason") or "").strip()
        if label:
            return label.strip("\"'`"), reason
    cleaned = text.strip().strip("\"'`")
    if cleaned in options:
        return cleaned, ""
    # 兜底：文本里恰好出现某个标签名
    for name in options:
        if name and name in text:
            return name, ""
    return cleaned, ""


def _class_attr(cls: type, name: str, default: Any) -> Any:
    """读子类的**类属性**（预设）；直接实例化时 `Classifier` 自己那几个是 slot 描述符，
    不能当值用——否则会拿到 `member_descriptor`（实测踩到）。"""
    value = getattr(cls, name, default)
    if isinstance(value, types.MemberDescriptorType):
        return default
    return value


def render_turns(turns: Sequence[Any]) -> str:
    """多轮会话 → 给 judge 看的纯文本（per-turn 工具归属）。"""
    lines: list[str] = []
    for turn in turns:
        prefix = "Human" if turn.role == "user" else "AI"
        lines.append(f"{prefix}: {turn.content}")
        for call in getattr(turn, "tools_called", None) or ():
            lines.append(f"  tool: {call.name} {call.args}")
    return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class Classifier:
    """LLM 分类器（可直接实例化；内置的 5 个是它的预设子类）。"""

    name: str
    labels: tuple[Label, ...]
    judge: Judge
    instructions: str = ""
    """判定指令；留空则用默认模板（标签描述本身就是边界）。"""
    allow_none: bool = False
    """True 时 judge 可以选 `NONE`（`label=None`，不算错）。"""
    skip_unlabeled: bool = True
    """样本没声明 `expected_labels[本分类器]` 时**直接跳过**（不调模型）。

    默认 True：分类器首先是闸门，没被要求判的样本不该花钱。
    想要「行为画像」（全样本的标签分布）就传 `skip_unlabeled=False`——
    分布本身是产出，但它按 LLM 调用次数计费，所以不默认开。
    """

    def __init__(
        self,
        *,
        system_one_provider: Any = None,
        name: str | None = None,
        labels: Sequence[Label | str] | None = None,
        instructions: str = "",
        allow_none: bool = False,
        skip_unlabeled: bool = True,
        eval_mode: Literal["llm", "hybrid", "system_one"] | None = None,
        llm_provider: Any = None,
        settings: Any = None,
    ) -> None:
        resolved_name = name or _class_attr(type(self), "name", "")
        if not isinstance(resolved_name, str) or not resolved_name.strip():
            raise ValueError("Classifier.name 不能为空")
        if labels is None:
            labels = _class_attr(type(self), "labels", ())
        resolved_labels = labels or ()
        normalized = tuple(
            label if isinstance(label, Label) else Label(label) for label in resolved_labels
        )
        if not normalized:
            raise ValueError(f"分类器 {resolved_name} 至少要有一个 Label")
        if eval_mode == "hybrid":
            # 分类本身就是一次 choice，没有「抽取」可混合（deepeval 同款：静默降为 llm）
            eval_mode = "llm"
        from sec.llm.calls import CallKind
        from sec.llm.judge import judge_and_provider

        _, judge = judge_and_provider(
            llm_provider,
            system_one_provider=system_one_provider,
            eval_mode=eval_mode,  # type: ignore[arg-type]
            settings=settings,
            kind=CallKind.EVALUATION_JUDGE,
        )
        object.__setattr__(self, "name", resolved_name)
        object.__setattr__(self, "labels", normalized)
        object.__setattr__(self, "judge", judge)
        object.__setattr__(
            self, "instructions", instructions or _class_attr(type(self), "instructions", "")
        )
        object.__setattr__(self, "allow_none", allow_none)
        object.__setattr__(self, "skip_unlabeled", skip_unlabeled)

    # ── 判定 ──────────────────────────────────────────────────

    async def aclassify(self, **columns: Any) -> ClassificationResult:
        """跑一次 N 选 1 判定并构造结果（子类通常不用覆写）。"""
        expected = None
        options = {label.name: label.description or label.name for label in self.labels}
        if self.allow_none:
            options[NONE_LABEL] = "以上都不符合"

        state = self._state_of(columns)
        rules = _RULES_ALLOW_NONE if self.allow_none else _RULES_STRICT
        if "conversation" in state:
            rules = f"{rules}\n{_RULE_MULTI_TURN}"
        head = self.instructions or (
            "你是一个分类器。给定下面的测试用例，请从所给的闭合标签集中**恰好**指定一个标签，"
            "并返回一个含两个字段的 JSON 对象：`label`（与标签列表中的写法完全一致的标签名）"
            "和 `reason`（为什么选它的简要说明，引用测试用例里的具体细节；"
            "**不要**虚构列表之外的标签）。"
        )
        instructions = "\n".join([head, "", rules])
        try:
            raw = await self.judge.choice(state, instructions, options=options)
        except Exception as exc:  # noqa: BLE001 — 单条失败不中断整批
            return self._result(
                None, expected, reason=f"执行失败: {type(exc).__name__}: {exc}", status="error"
            )

        label, reason_text = _parse_choice(raw, options)
        if label not in options:
            # 模型回了一个不存在的标签 → 当作没判出来（error 而不是静默成 None）
            return self._result(
                None, expected, reason=f"judge 返回未知标签 {label!r}", status="error"
            )
        # 记下**实际**用的后端：报告能自证「这次真的是 Jev / LLM」
        backend = type(self.judge).__name__
        if label == NONE_LABEL:
            return self._result(
                None,
                expected,
                reason="judge 判定：以上都不符合",
                raw=raw,
                backend=backend,
            )
        return self._result(label, expected, reason=reason_text, raw=raw, backend=backend)

    def _result(
        self,
        label: str | None,
        expected: str | None,
        *,
        reason: str = "",
        status: Any = "scored",
        **traces: Any,
    ) -> ClassificationResult:
        return ClassificationResult(
            classifier=self.name,
            label=label,
            expected=expected,
            reason=reason,
            status=status,
            traces=traces,
        )

    def _state_of(self, columns: dict[str, Any]) -> dict[str, Any]:
        """单轮取非空列；多轮把 `turns` 渲染成 `conversation`。

        修掉一个真 bug：以前多轮样本只取 `response`（不存在）→ state 为空 →
        分类器在「什么都没给」的情况下判定。
        """
        turns = columns.get("turns")
        if turns is not None:
            return {"conversation": render_turns(turns)}
        return {key: value for key, value in columns.items() if value is not None}

    def expected_of(self, sample: Any) -> str | None:
        """从样本的 `expected_labels` 取本分类器的期望值。"""
        mapping = getattr(sample, "expected_labels", None) or {}
        return mapping.get(self.name)

    def required_columns(self) -> tuple[str, ...]:
        """单轮需要的列。**多轮由 runner 换成 `turns`**（见 `_classify`）。"""
        return ("user_input", "response")

    def __repr__(self) -> str:
        names = [label.name for label in self.labels]
        return f"{type(self).__name__}(name={self.name!r}, labels={names})"
