"""提案器：RSI 的「改什么」那一半（**预留**）。

outer loop 有三个旋钮，本模块只管第一个：

| 旋钮 | 在哪 | 答的问题 |
| --- | --- | --- |
| 改什么 | **本模块** | 候选从哪来（反思 / 历史 / 归纳 / 轨迹） |
| 能不能改 | `rsi/bounds.py` | 这个字段允许动吗（stage / pinned / meta） |
| 改完留不留 | `rsi/guard.py`（预留） | 这点提升是真的吗（噪声 / 泄漏 / 一致性） |

**注意 `TOOLKITS` 里混了一个 `kind="protocol"` 的条目**（`hda-rsi-toolkit`）：
HDA 不改任何字段，它规定的是「怎么看增益」——详见 [[rsi/guard]] 的三段分解。

**当前只实现了 `SingleMutationProposer`**（= `default-rsi-toolkit`：每轮一个假设、一处改动），
它也是 `GeneticOptimizer` 内部用的那套变异逻辑。其余 9 个工具包在 `TOOLKITS` 里登记了
名字 / 论文 / 机制 / 目标字段，实现时各补一个 `Proposer` 子类即可——**不要在这里写
半成品策略**，没实现的就该显式缺席。

设计文档：docs/notes/SecGoferAgent/rsi/proposer.md
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from sec.llm.calls import CallKind, call_kind
from sec.messages.message import Message
from sec.prompt import from_dict, parse_json
from sec.rsi.optimize import ImprovePrompt, ImprovePromptInput, ImprovePromptOutput

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from sec.llm.base import ModelProvider
    from sec.rsi.optimize import PromptCandidate

__all__ = [
    "TOOLKITS",
    "Proposer",
    "ProposerSpec",
    "SingleMutationProposer",
]

Status = Literal["implemented", "reserved"]
Kind = Literal["proposer", "protocol"]


@dataclass(frozen=True, slots=True)
class ProposerSpec:
    """一个 RSI 工具包登记项（名字 / 论文 / 机制 / 目标字段 / 状态）。"""

    name: str
    mechanism: str
    paper: str = ""
    target: tuple[str, ...] = ("instructions",)
    """它改哪些 harness 字段（必须是 `harness.diff.FIELD_PATHS` 的子集）。

    `()` = 不改任何字段——那是**评估协议**（`kind="protocol"`），不是提案器。
    """
    status: Status = "reserved"
    kind: Kind = "proposer"


TOOLKITS: tuple[ProposerSpec, ...] = (
    ProposerSpec(
        name="default-rsi-toolkit",
        mechanism="试跑、反思、提升：每轮一个假设、一处改动",
        target=("instructions",),
        status="implemented",
    ),
    ProposerSpec(
        name="opro-rsi-toolkit",
        mechanism="OPRO：从已评分指令的历史中生成新指令",
        paper="https://arxiv.org/abs/2309.03409",
    ),
    ProposerSpec(
        name="ape-rsi-toolkit",
        mechanism="APE：从示例中归纳候选指令",
        paper="https://arxiv.org/abs/2211.01910",
    ),
    ProposerSpec(
        name="ace-rsi-toolkit",
        mechanism="ACE：把 Trace 中的经验提炼成 playbook",
        paper="https://arxiv.org/abs/2510.04618",
        target=("bindings.knowledge",),
    ),
    ProposerSpec(
        name="awm-rsi-toolkit",
        mechanism="AWM：从成功的运行中归纳出工作流",
        paper="https://arxiv.org/abs/2409.07429",
        target=("instructions", "bindings.tools"),
    ),
    ProposerSpec(
        name="skilladam-rsi-toolkit",
        mechanism="SkillAdam：持续更新问题记录，按评分变化调整 Skill 编辑预算",
        paper="https://arxiv.org/abs/2609.08944",
        target=("bindings.skills",),
    ),
    ProposerSpec(
        name="skillopt-rsi-toolkit",
        mechanism="SkillOpt：限制文本编辑幅度，按评分筛选候选，训练轮次之间总结经验",
        paper="https://arxiv.org/abs/2605.23904",
        target=("bindings.skills",),
    ),
    ProposerSpec(
        name="openskill-rsi-toolkit",
        mechanism="OpenSkill：先外部检索与独立虚拟验证构建技能，再评测冻结的 State",
        paper="https://arxiv.org/abs/2606.06741",
        target=("bindings.skills",),
    ),
    ProposerSpec(
        name="trace-rsi-toolkit",
        mechanism="TRACE：对比成功与失败轨迹，进化技能库并测量一致性",
        paper="https://arxiv.org/abs/2608.22793",
        target=("bindings.skills",),
    ),
    ProposerSpec(
        name="rrsi-rsi-toolkit",
        mechanism=(
            "RRSI：退火收紧修改预算，Critic 过滤基准过拟合，"
            "Pruner 报告不再挣得位置的组件，选择只看噪声下限与 token 成本"
        ),
        paper="https://arxiv.org/abs/2609.24972",
        target=("bindings.skills", "instructions"),
    ),
    ProposerSpec(
        name="hda-rsi-toolkit",
        mechanism=(
            "HDA：把增益拆成过拟合 / 测试时算力 / 可泛化三段，先做配对显著性检验，不显著就停止归因"
        ),
        paper="https://arxiv.org/abs/2610.22466",
        target=(),
        status="reserved",
        kind="protocol",
    ),
)


class Proposer(Protocol):
    """提案器：给定当前版本与（可选的）历史，产出一版**只改一处**的候选。

    返回 `None` = 这一轮不出候选（LLM 没给出新东西 / 该提的已经提过了）。
    """

    async def propose(
        self,
        *,
        current: dict[str, str],
        key: str,
        feedback: str = "",
        history: Sequence[PromptCandidate] = (),
    ) -> dict[str, str] | None: ...


class SingleMutationProposer:
    """`default-rsi-toolkit`：每轮一个假设、一处改动。

    与 `GeneticOptimizer` 里的变异同源（都走 `ImprovePrompt`），区别是这里把
    「提案」单独抽出来——将来 OPRO / APE 等只是换一个提案器，选择逻辑不用动。
    """

    def __init__(
        self,
        provider: ModelProvider | None = None,
        *,
        mutator: Callable[[str, str, str], Awaitable[str]] | None = None,
    ) -> None:
        self.provider = provider
        self._mutator = mutator
        self.prompt = ImprovePrompt()

    async def propose(
        self,
        *,
        current: dict[str, str],
        key: str,
        feedback: str = "",
        history: Sequence[PromptCandidate] = (),
    ) -> dict[str, str] | None:
        if key not in current:
            raise KeyError(f"{key!r} 不在候选里（已有 {sorted(current)}）")
        del history  # default-rsi 不看历史；OPRO 才会用
        instruction = current[key]
        if self._mutator is not None:
            new_text = await self._mutator(key, instruction, feedback)
        else:
            new_text = await self._ask(key, instruction, feedback)
        new_text = (new_text or "").strip()
        if not new_text or new_text == instruction.strip():
            return None
        return {**current, key: new_text}

    async def _ask(self, key: str, instruction: str, feedback: str) -> str:
        if self.provider is None:
            raise ValueError("SingleMutationProposer 需要 provider 或 mutator 之一")
        prompt = self.prompt.to_string(
            ImprovePromptInput(key=key, instruction=instruction, feedback=feedback)
        )
        with call_kind(CallKind.EVALUATION_OPTIMIZE):
            response = await self.provider.complete([Message.user(prompt)])
        data = parse_json(response.text or "")
        if data is None:
            return ""
        try:
            return from_dict(ImprovePromptOutput, data).instruction
        except Exception:  # noqa: BLE001 — 脏输出当作「没变异」
            return ""
