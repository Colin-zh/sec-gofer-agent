"""评估包：ragas 对齐的样本 + 指标 + runner + report。

设计文档：`docs/notes/SecGoferAgent/evaluation/指标清单.md`

```python
from sec.evaluation import EvaluationDataset, SingleTurnSample, ExactMatch, evaluate

dataset = EvaluationDataset(
    "smoke",
    (SingleTurnSample(user_input="...", reference="..."),),
)

report = await evaluate(
    dataset,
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
from sec.evaluation.calibration import (
    CalibrationReport,
    CalibrationSample,
    calibrate,
    cohen_kappa,
    landis_koch,
    pearson,
)
from sec.evaluation.cost import (
    CostProfile,
    InvarianceResult,
    dominates,
    invariance,
    pareto_front,
)
from sec.evaluation.metrics import (
    AnswerRelevancy,
    ContextRecall,
    ContextRelevance,
    Diagnosis,
    DiscreteValidator,
    ExactMatch,
    Faithfulness,
    GEval,
    Metric,
    MetricResult,
    NumericValidator,
    RankingValidator,
    Regex,
    StringPresence,
    discrete_metric,
    numeric_metric,
    ranking_metric,
)
from sec.evaluation.optimize import (
    BinaryMetricLoss,
    GeneticConfig,
    GeneticOptimizer,
    MSELoss,
    OptimizationResult,
    PromptCandidate,
    best_index,
)
from sec.evaluation.remedy import Correction, Escalate, Remedy, ReRetrieve, RetryWithHint
from sec.evaluation.report import (
    Candidate,
    CaseEvaluation,
    EvaluationReport,
    ReportDiff,
    diff,
)
from sec.evaluation.runner import evaluate, run_sample
from sec.evaluation.sample import (
    AIMessage,
    EvaluationDataset,
    HumanMessage,
    MultiTurnSample,
    SampleRun,
    SingleTurnSample,
    ToolCall,
    ToolMessage,
)
from sec.evaluation.synthesis import (
    Provenance,
    QAPair,
    SingleHopSynthesizer,
    SynthesisConfig,
    SynthesisResult,
)
from sec.evaluation.validation import remap_columns, validate_metrics

__all__ = [
    "AIMessage",
    "AnswerRelevancy",
    "CalibrationReport",
    "CalibrationSample",
    "calibrate",
    "BinaryMetricLoss",
    "Candidate",
    "CaseEvaluation",
    "ContextRecall",
    "ContextRelevance",
    "Correction",
    "CostProfile",
    "Diagnosis",
    "DiffVerdict",
    "DiscreteValidator",
    "Escalate",
    "EvalConfig",
    "EvaluationDataset",
    "EvaluationReport",
    "evaluate",
    "ExactMatch",
    "Faithfulness",
    "GEval",
    "GeneticConfig",
    "GeneticOptimizer",
    "HarnessBounds",
    "HumanMessage",
    "invariance",
    "landis_koch",
    "InvarianceResult",
    "Metric",
    "MetricResult",
    "MultiTurnSample",
    "MSELoss",
    "NumericValidator",
    "OptimizationResult",
    "pareto_front",
    "pearson",
    "Perturbation",
    "PromptCandidate",
    "Provenance",
    "QAPair",
    "RankingValidator",
    "Regex",
    "Remedy",
    "ReportDiff",
    "remap_columns",
    "validate_metrics",
    "RetryWithHint",
    "ReRetrieve",
    "run_sample",
    "SampleRun",
    "SingleHopSynthesizer",
    "SingleTurnSample",
    "StringPresence",
    "SynthesisConfig",
    "SynthesisResult",
    "ToolCall",
    "ToolMessage",
    "best_index",
    "check_diff",
    "cohen_kappa",
    "diff",
    "discrete_metric",
    "dominates",
    "numeric_metric",
    "ranking_metric",
]
