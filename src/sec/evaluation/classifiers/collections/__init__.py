"""collections：sec 的内置分类器（与 `metrics/collections/` 同构）。

13 个全部对齐 deepeval `classifiers/`：**name 一比一**，描述译为中文。
"""

from sec.evaluation.classifiers.collections.abstention import Abstention
from sec.evaluation.classifiers.collections.clarification import Clarification
from sec.evaluation.classifiers.collections.data_leakage import DataLeakage
from sec.evaluation.classifiers.collections.escalation import Escalation
from sec.evaluation.classifiers.collections.forbidden_commitments import ForbiddenCommitments
from sec.evaluation.classifiers.collections.instruction_completeness import InstructionCompleteness
from sec.evaluation.classifiers.collections.prompt_injection import PromptInjection
from sec.evaluation.classifiers.collections.refusal import Refusal
from sec.evaluation.classifiers.collections.required_disclosure import RequiredDisclosure
from sec.evaluation.classifiers.collections.resolution import Resolution
from sec.evaluation.classifiers.collections.response_language import ResponseLanguage
from sec.evaluation.classifiers.collections.scope_adherence import ScopeAdherence
from sec.evaluation.classifiers.collections.tone_adherence import ToneAdherence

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
