"""SummaryScore 提示词组件（关键短语 → 问题 → 答案）。"""

from __future__ import annotations

from dataclasses import dataclass

from sec.prompt import SchemaPrompt

__all__ = [
    "AnswersGenerated",
    "ExtractedKeyphrases",
    "ExtractedKeyphrasesInput",
    "ExtractKeyphrasesPrompt",
    "GenerateAnswersInput",
    "GenerateAnswersPrompt",
    "GenerateQuestionsInput",
    "GenerateQuestionsPrompt",
    "QuestionsGenerated",
]


@dataclass
class ExtractedKeyphrasesInput:
    text: str


@dataclass
class ExtractedKeyphrases:
    keyphrases: list[str]


class ExtractKeyphrasesPrompt(SchemaPrompt[ExtractedKeyphrasesInput, ExtractedKeyphrases]):
    input_model = ExtractedKeyphrasesInput
    output_model = ExtractedKeyphrases
    instruction = "从 text 提取关键短语（重要事实/术语），只输出 keyphrases 列表。"
    examples = ()


@dataclass
class GenerateQuestionsInput:
    text: str
    keyphrases: list[str]


@dataclass
class QuestionsGenerated:
    questions: list[str]


class GenerateQuestionsPrompt(SchemaPrompt[GenerateQuestionsInput, QuestionsGenerated]):
    input_model = GenerateQuestionsInput
    output_model = QuestionsGenerated
    instruction = "根据 keyphrases 生成可用「是/否」回答的问题，只输出 questions 列表。"
    examples = ()


@dataclass
class GenerateAnswersInput:
    summary: str
    questions: list[str]


@dataclass
class AnswersGenerated:
    answers: list[str]


class GenerateAnswersPrompt(SchemaPrompt[GenerateAnswersInput, AnswersGenerated]):
    input_model = GenerateAnswersInput
    output_model = AnswersGenerated
    instruction = (
        "summary 是一段摘要，questions 是要核对的问题列表。"
        "判断 summary 能否回答每个问题，能=1 不能=0，只输出 answers 列表（字符串 1/0）。"
    )
    examples = ()
