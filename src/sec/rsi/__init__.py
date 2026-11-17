"""rsi 包：Recursive Self-Improvement 的 outer loop。

**它不测量、不评估**——它只回答三个问题：

0. **候选从哪来**（`Proposer` / `TOOLKITS`）：10 个 RSI 工具包按提案器实现，
   目前只有 `default-rsi-toolkit`（一轮一改）落地，其余登记为 reserved。
1. **能改什么**（`HarnessBounds` / `check_diff`）：字段级边界 + 三个阶段门。
2. **怎么改**（`GeneticOptimizer`）：受约束的指令搜索，`Loss` 显式声明方向。
3. **改了留不留**（调用方用 `evaluation.diff()` + `check_diff`）：本包只提供判据原料。

依赖方向是单向的：

```
rsi ──→ evaluation   （用测量结果：evaluate / ReportDiff）
 │
 └───→ harness       （用 AgentDefinition / FIELD_PATHS）
evaluation ──→       （不知道 rsi 存在）
```

**为什么单独成包**：`evaluation` 的职责是「测得多准」，`rsi` 的职责是「改得对不对」。
混在一起会让 `import sec.evaluation` 顺手拉进搜索器，也会让测量包被迫承载
「哪些字段可改」这种属于被测对象的概念。

设计文档：docs/notes/SecGoferAgent/rsi/bounds.md
"""

from sec.rsi.bounds import (
    ALWAYS_PINNED,
    DEFAULT_MUTABLE,
    DEFAULT_PINNED,
    CostClass,
    DiffVerdict,
    HarnessBounds,
    check_diff,
)
from sec.rsi.guard import (
    Consistency,
    GuardVerdict,
    Leakage,
    check_consistency,
    check_leakage,
    noise_floor,
)
from sec.rsi.optimize import (
    BinaryMetricLoss,
    GeneticConfig,
    GeneticOptimizer,
    ImprovePrompt,
    ImprovePromptInput,
    ImprovePromptOutput,
    Loss,
    MSELoss,
    OptimizationResult,
    PromptCandidate,
    best_index,
)
from sec.rsi.proposer import (
    TOOLKITS,
    Kind,
    Proposer,
    ProposerSpec,
    SingleMutationProposer,
)

__all__ = [
    "ALWAYS_PINNED",
    "BinaryMetricLoss",
    "Consistency",
    "CostClass",
    "DEFAULT_MUTABLE",
    "DEFAULT_PINNED",
    "DiffVerdict",
    "GeneticConfig",
    "GeneticOptimizer",
    "GuardVerdict",
    "HarnessBounds",
    "Kind",
    "ImprovePrompt",
    "ImprovePromptInput",
    "ImprovePromptOutput",
    "Leakage",
    "Loss",
    "MSELoss",
    "OptimizationResult",
    "PromptCandidate",
    "Proposer",
    "ProposerSpec",
    "SingleMutationProposer",
    "TOOLKITS",
    "best_index",
    "check_consistency",
    "check_diff",
    "check_leakage",
    "noise_floor",
]
