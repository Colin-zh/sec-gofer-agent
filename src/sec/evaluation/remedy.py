"""自愈：从「诊断」到「纠正」再到「重跑一次」。

**边界**（见 docs/notes/SecGoferAgent/evaluation/remedy.md）：

| SDK 给 | SDK 不给 |
| --- | --- |
| `Remedy` 协议 + 3 个内置策略 | 自己修改 `Agent.instructions` |
| 「注入纠正消息再跑一次」的回路 | 多轮无界重试 |
| `max_attempts=1` 硬上限 | 成本预算策略（平台决定） |

**为什么只影响这一次 run**：改 `instructions` 会把偶发问题变成永久规则，
且下次评估的 baseline 就变了。纠正走 `user_messages`（会话内临时）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from sec.evaluation.metric import Diagnosis

if TYPE_CHECKING:
    from sec.evaluation.dataset import Case, CaseRun
    from sec.evaluation.report import CaseEvaluation


__all__ = ["Correction", "Escalate", "ReRetrieve", "Remedy", "RetryWithHint"]


@dataclass(frozen=True, slots=True)
class Correction:
    """一次纠正的具体做法：往会话里追加一条 user 消息，然后重跑。"""

    message: str
    reason: str = ""


@runtime_checkable
class Remedy(Protocol):
    """从「失败的一次评估」推导「下一次该怎么说」。

    `name` 是只读属性：实现方都是 frozen dataclass，可写字段不满足协议。
    """

    @property
    def name(self) -> str: ...

    def propose(
        self,
        case: Case,
        run: CaseRun,
        evaluation: CaseEvaluation,
    ) -> Correction | None: ...


@dataclass(frozen=True, slots=True)
class RetryWithHint:
    """把 `Diagnosis.suggestion` 塞回 prompt —— 最便宜、最常用的一招。"""

    name: str = "retry_with_hint"
    prefix: str = "[上次的问题]"

    def propose(self, case: Case, run: CaseRun, evaluation: CaseEvaluation) -> Correction | None:
        diagnoses: list[Diagnosis] = [
            m.diagnosis for m in evaluation.metrics if not m.passed and m.diagnosis is not None
        ]
        if not diagnoses:
            return None
        hints = [d.suggestion for d in diagnoses if d.suggestion]
        evidence = [e for d in diagnoses for e in d.evidence]
        if not hints and not evidence:
            return None
        parts = [f"{self.prefix} 请按下面的要求重新作答。"]
        parts.extend(f"- {h}" for h in dict.fromkeys(hints))
        if evidence:
            parts.append(f"- 有问题的部分：{'; '.join(dict.fromkeys(evidence))[:300]}")
        return Correction(message="\n".join(parts), reason=f"{len(diagnoses)} 个诊断")


@dataclass(frozen=True, slots=True)
class Escalate:
    """不做任务级纠正，只让模型「重读要求再答一次」。

    适合 `Diagnosis.category` 不认识的情况——比盲目给提示安全。
    """

    name: str = "escalate"

    def propose(self, case: Case, run: CaseRun, evaluation: CaseEvaluation) -> Correction | None:
        if not evaluation.metrics or all(m.passed for m in evaluation.metrics):
            return None
        return Correction(
            message="[重试] 上一条回答没通过校验。请重新读一遍任务要求和已知信息，直接给出结论。",
            reason="通用重试",
        )


@dataclass(frozen=True, slots=True)
class ReRetrieve:
    """针对「检索没拿到依据」的诊断：要求模型先检索再回答。

    **只改这一轮的提示词，不改检索参数**——真正调 `top_k` / `corpora` 需要
    `Cognition` 接入（P3），且那属于「换配置」，应该走 `bounds` 判定，
    而不是在一次 run 里偷偷改。
    """

    name: str = "re_retrieve"
    categories: tuple[str, ...] = (
        "retrieval_miss",
        "retrieval_noise",
        "retrieval_ranking",
        "unsupported_claim",
    )

    def propose(self, case: Case, run: CaseRun, evaluation: CaseEvaluation) -> Correction | None:
        hit = [
            m.diagnosis
            for m in evaluation.metrics
            if not m.passed and m.diagnosis is not None and m.diagnosis.category in self.categories
        ]
        if not hit:
            return None
        missing = [e for d in hit for e in d.evidence]
        parts = [
            "[需要依据] 上一轮回答缺少可核对的依据。请先检索/查阅相关资料，"
            "只根据查到的内容作答；查不到就明确说「没有找到」。",
        ]
        if missing:
            parts.append(f"缺失的信息：{'; '.join(dict.fromkeys(missing))[:300]}")
        return Correction(message="\n".join(parts), reason="检索型诊断")
