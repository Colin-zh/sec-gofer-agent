"""classifier 包：闭合标签集上的单标签判定（与 `metrics/` 并列的原语）。

结构对齐 `metrics/`：

```text
classifier/
├── base.py           Classifier（可直接实例化）
├── result.py         Label / ClassificationResult / NONE_LABEL
├── validators.py     validate_classifiers（两个方向）
└── collections/      内置的 13 个（一个一文件，对齐 deepeval）
```

入口：`from sec.evaluation.classifiers import Classifier, Label, Refusal`
"""

from sec.evaluation.classifiers.base import Classifier
from sec.evaluation.classifiers.collections import (
    Abstention,
    Clarification,
    DataLeakage,
    Escalation,
    ForbiddenCommitments,
    InstructionCompleteness,
    PromptInjection,
    Refusal,
    RequiredDisclosure,
    Resolution,
    ResponseLanguage,
    ScopeAdherence,
    ToneAdherence,
)
from sec.evaluation.classifiers.result import NONE_LABEL, ClassificationResult, Label
from sec.evaluation.classifiers.validators import validate_classifiers

__all__ = [
    "NONE_LABEL",
    "Abstention",
    "Clarification",
    "ClassificationResult",
    "Classifier",
    "DataLeakage",
    "Escalation",
    "ForbiddenCommitments",
    "InstructionCompleteness",
    "Label",
    "PromptInjection",
    "Refusal",
    "RequiredDisclosure",
    "Resolution",
    "ResponseLanguage",
    "ScopeAdherence",
    "ToneAdherence",
    "validate_classifiers",
]
