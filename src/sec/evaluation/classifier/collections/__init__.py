"""collections：sec 的内置分类器（与 `metrics/collections/` 同构）。

13 个全部对齐 deepeval `classifiers/`：**name 一比一**，描述译为中文。
"""

from sec.evaluation.classifier.collections.abstention import Abstention
from sec.evaluation.classifier.collections.clarification import Clarification
from sec.evaluation.classifier.collections.data_leakage import DataLeakage
from sec.evaluation.classifier.collections.escalation import Escalation
from sec.evaluation.classifier.collections.forbidden_commitments import ForbiddenCommitments
from sec.evaluation.classifier.collections.instruction_completeness import InstructionCompleteness
from sec.evaluation.classifier.collections.prompt_injection import PromptInjection
from sec.evaluation.classifier.collections.refusal import Refusal
from sec.evaluation.classifier.collections.required_disclosure import RequiredDisclosure
from sec.evaluation.classifier.collections.resolution import Resolution
from sec.evaluation.classifier.collections.response_language import ResponseLanguage
from sec.evaluation.classifier.collections.scope_adherence import ScopeAdherence
from sec.evaluation.classifier.collections.tone_adherence import ToneAdherence

__all__ = [
    "Abstention",
    "Clarification",
    "DataLeakage",
    "Escalation",
    "ForbiddenCommitments",
    "InstructionCompleteness",
    "PromptInjection",
    "Refusal",
    "RequiredDisclosure",
    "Resolution",
    "ResponseLanguage",
    "ScopeAdherence",
    "ToneAdherence",
]
