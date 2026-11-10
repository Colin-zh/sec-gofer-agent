"""评估包：dataset + metric + runner + report。

设计文档：`docs/notes/SecGoferAgent/evaluation/评估总览.md`

```python
from sec.evaluation import Case, Dataset, ExactMatch, evaluate

report = await evaluate(
    Dataset("smoke", (Case(id="c1", task="...", expected="..."),)),
    [ExactMatch()],
    settings=settings,
    agent=agent,
)
print(report.render())
```
"""

from sec.evaluation.bounds import (
    DiffVerdict,
    EvalConfig,
    HarnessBounds,
    Perturbation,
    check_diff,
)
from sec.evaluation.cost import (
    CostProfile,
    InvarianceResult,
    dominates,
    invariance,
    pareto_front,
)
from sec.evaluation.dataset import Case, CaseRun, Dataset
from sec.evaluation.judges import (
    AnswerRelevancy,
    ContextPrecision,
    ContextRecall,
    Faithfulness,
    GEval,
)
from sec.evaluation.metric import (
    Contains,
    Diagnosis,
    ExactMatch,
    Metric,
    MetricResult,
    Regex,
    ToolCall,
)
from sec.evaluation.remedy import Correction, Escalate, Remedy, ReRetrieve, RetryWithHint
from sec.evaluation.report import (
    Candidate,
    CaseEvaluation,
    EvaluationReport,
    ReportDiff,
    diff,
)
from sec.evaluation.runner import evaluate, run_case

__all__ = [
    "Case",
    "CaseEvaluation",
    "CaseRun",
    "AnswerRelevancy",
    "Candidate",
    "Contains",
    "ContextPrecision",
    "ContextRecall",
    "Correction",
    "CostProfile",
    "Dataset",
    "DiffVerdict",
    "EvalConfig",
    "Diagnosis",
    "Escalate",
    "EvaluationReport",
    "evaluate",
    "ExactMatch",
    "Faithfulness",
    "GEval",
    "HarnessBounds",
    "invariance",
    "InvarianceResult",
    "pareto_front",
    "Perturbation",
    "Metric",
    "MetricResult",
    "Regex",
    "Remedy",
    "ReportDiff",
    "RetryWithHint",
    "ReRetrieve",
    "run_case",
    "ToolCall",
    "check_diff",
    "diff",
    "dominates",
]
