"""guardrails 包 —— 安全护栏。

Guard 门面 + Validator 基类（builtins 内置 validator）+ 审批策略（HITL）。
"""

from sec.guardrails.api import PRESETS, Guardrails, ValidatorConfig
from sec.guardrails.builtins import (
    BanList,
    ContainsString,
    DetectJailbreak,
    DetectPII,
    EndsWith,
    ExcludeSQLPredicates,
    GibberishText,
    HasURL,
    LLMCritic,
    LLMValidator,
    LogicCheck,
    Lowercase,
    OneLine,
    PolitenessCheck,
    ProfanityFree,
    PromptInjectionDetector,
    ProvenanceLLM,
    ReadingTime,
    RegexMatch,
    ResponsivenessCheck,
    RestrictToTopic,
    SecretsPresent,
    ToxicLanguageLLM,
    UnusualPrompt,
    Uppercase,
    ValidChoices,
    ValidHTML,
    ValidJSON,
    ValidLength,
    ValidRange,
    ValidSQL,
    ValidURL,
    WebSanitization,
)
from sec.guardrails.builtins.tool_call_approval import ToolCallApproval
from sec.guardrails.guard import Guard
from sec.guardrails.policy import ApprovalPolicy, PolicyDecision, ReadOnlyApprovalPolicy
from sec.guardrails.validator import (
    ContentType,
    InfraRequirement,
    OnFailAction,
    RiskCategory,
    UseCase,
    ValidationResult,
    Validator,
)

__all__ = [
    "Guardrails",
    "ValidatorConfig",
    "PRESETS",
    "Guard",
    "Validator",
    "LLMValidator",
    "ValidationResult",
    "OnFailAction",
    "UseCase",
    "RiskCategory",
    "InfraRequirement",
    "ContentType",
    # 基础（规则式）
    "RegexMatch",
    "ValidLength",
    "SecretsPresent",
    "DetectPII",
    "ValidChoices",
    "ValidRange",
    "ValidURL",
    "ValidJSON",
    "ValidSQL",
    "ExcludeSQLPredicates",
    "WebSanitization",
    # 工具审批
    "ToolCallApproval",
    # P2 规则式
    "ValidHTML",
    "OneLine",
    "ContainsString",
    "EndsWith",
    "HasURL",
    "Lowercase",
    "Uppercase",
    "BanList",
    "ProfanityFree",
    "ReadingTime",
    "GibberishText",
    # LLM 式
    "ToxicLanguageLLM",
    "PromptInjectionDetector",
    "DetectJailbreak",
    "UnusualPrompt",
    "PolitenessCheck",
    "ResponsivenessCheck",
    "RestrictToTopic",
    "LogicCheck",
    "LLMCritic",
    "ProvenanceLLM",
    # 策略（HITL）
    "ApprovalPolicy",
    "PolicyDecision",
    "ReadOnlyApprovalPolicy",
]
