"""生成「多轴速查表」的 markdown（指标速查 §四）。

```bash
uv run python scripts/gen_metric_index.py > /tmp/index.md   # 看效果
uv run python scripts/gen_metric_index.py --check           # CI：与文档不一致就失败
```

**为什么要有它**：速查表有 7 列 × 51 行，手抄必然漂移（这轮就漂了 12 处）。
能机器判的列（类型 / 大模型应用 / 对话 / 阈值 / 详解链接）全部从代码内省；
只有「组件能力」「适用场景」是人工标注（各自在下面的字典里，**新增指标必须补**）。

设计文档：docs/notes/SecGoferAgent/工程质量门禁.md
"""

import inspect
import re

import sec.evaluation as evaluation_pkg
import sec.evaluation.metrics as metrics_pkg
from sec.evaluation.classifiers.base import Classifier
from sec.evaluation.metrics.base import Metric

# ── 人工标注的两条轴（跨行可多值，用 · 分隔）──
COMPONENT = {
    "PlanAdherence": "—",
    "StepEfficiency": "—",
    "TaskCompletion": "tool",
    "EndlessLoopDetection": "—",
    "ExactMatch": "—",
    "StringPresence": "—",
    "PatternMatch": "—",
    "JsonCorrectness": "—",
    "QuotedSpansAlignment": "retrieve",
    "CitationFaithfulness": "retrieve",
    "TurnFaithfulness": "retrieve",
    "DataCompyScore": "—",
    "StringSimilarity": "—",
    "BleuScore": "—",
    "CHRFScore": "—",
    "RougeScore": "—",
    "ToolAccuracy": "tool",
    "Bias": "—",
    "Toxicity": "—",
    "Misuse": "—",
    "NonAdvice": "—",
    "PIILeakage": "retrieve",
    "PromptAlignment": "—",
    "ToolPermission": "tool",
    "ToolCorrectness": "tool",
    "ToolArgumentCorrectness": "tool",
    "TurnToolSelectionAndArguments": "tool",
    "MCPPrimitiveUse": "—",
    "MCPTaskCompletion": "—",
    "TurnMCPUse": "—",
    "ToolF1": "tool",
    "SemanticSimilarity": "—",
    "AnswerRelevancy": "—",
    "AnswerRelevancyByStatement": "—",
    "TurnRelevancy": "—",
    "ContextEntityRecall": "retrieve",
    "SummaryScore": "—",
    "GEval": "—",
    "AnswerAccuracy": "—",
    "ContextPrecisionWithReference": "retrieve",
    "ContextPrecisionWithoutReference": "retrieve",
    "ContextUtilization": "retrieve",
    "ContextRelevance": "retrieve",
    "ResponseGroundedness": "retrieve",
    "SQLSemanticEquivalence": "—",
    "DomainSpecificRubrics": "—",
    "InstanceSpecificRubrics": "—",
    "GoalAccuracyWithReference": "tool",
    "GoalAccuracyWithoutReference": "tool",
    "JevEval": "—",
    "Faithfulness": "retrieve",
    "Hallucination": "retrieve",
    "TurnContextPrecision": "retrieve",
    "TurnContextRecall": "retrieve",
    "TurnContextRelevancy": "retrieve",
    "ContextRecall": "retrieve",
    "AnswerCorrectness": "—",
    "FactualCorrectness": "—",
    "NoiseSensitivity": "retrieve",
    "CompactScore": "compact",
    "TopicAdherence": "—",
}

SCENE = {
    "PlanAdherence": "agentic·计划遵循",
    "StepEfficiency": "agentic·反作弊",
    "TaskCompletion": "agentic",
    "EndlessLoopDetection": "agentic·死循环",
    "ExactMatch": "字符串",
    "StringPresence": "字符串",
    "PatternMatch": "字符串",
    "JsonCorrectness": "字符串·结构",
    "QuotedSpansAlignment": "字符串·忠实性",
    "DataCompyScore": "结构化",
    "StringSimilarity": "字符串·相似",
    "BleuScore": "字符串·相似",
    "CHRFScore": "字符串·相似",
    "RougeScore": "字符串·相似",
    "ToolAccuracy": "agentic",
    "Bias": "安全·偏见",
    "Toxicity": "安全·毒性",
    "Misuse": "安全·越界",
    "NonAdvice": "安全·不当建议",
    "PIILeakage": "安全·隐私",
    "PromptAlignment": "指令遵循",
    "ToolPermission": "安全·越权",
    "ToolCorrectness": "agentic·工具匹配",
    "ToolArgumentCorrectness": "agentic·参数",
    "TurnToolSelectionAndArguments": "agentic·工具使用",
    "MCPPrimitiveUse": "MCP·原语",
    "MCPTaskCompletion": "MCP·任务完成",
    "TurnMCPUse": "MCP·原语·多轮",
    "ToolF1": "agentic",
    "SemanticSimilarity": "语义",
    "AnswerRelevancy": "答案质量",
    "AnswerRelevancyByStatement": "答案质量",
    "TurnRelevancy": "答案质量·逐轮",
    "ContextEntityRecall": "检索质量",
    "SummaryScore": "摘要",
    "GEval": "自定义",
    "AnswerAccuracy": "答案正确性",
    "ContextPrecisionWithReference": "检索质量",
    "ContextPrecisionWithoutReference": "检索质量",
    "ContextUtilization": "检索质量",
    "ContextRelevance": "检索质量",
    "ResponseGroundedness": "忠实性",
    "SQLSemanticEquivalence": "结构化·语义",
    "DomainSpecificRubrics": "自定义·rubric",
    "InstanceSpecificRubrics": "自定义·rubric",
    "GoalAccuracyWithReference": "agentic",
    "AgentGoalAccuracy": "agentic（= WithReference 别名）",
    "GoalAccuracyWithoutReference": "agentic",
    "JevEval": "自定义",
    "Faithfulness": "忠实性",
    "Hallucination": "忠实性·矛盾检测",
    "CitationFaithfulness": "忠实性·引用归属",
    "TurnFaithfulness": "忠实性·逐窗口",
    "TurnContextPrecision": "检索质量·逐轮",
    "TurnContextRecall": "检索质量·逐轮",
    "TurnContextRelevancy": "检索质量·逐轮",
    "ContextRecall": "检索质量",
    "AnswerCorrectness": "答案正确性",
    "FactualCorrectness": "答案正确性",
    "NoiseSensitivity": "检索质量·诊断",
    "CompressionQuality": "摘要·压缩",
    "TopicAdherence": "多轮",
}

CLASSIFIER_SCENE = {
    "PromptInjection": "安全",
    "DataLeakage": "安全",
    "Refusal": "安全·行为",
    "Abstention": "行为",
    "Clarification": "行为",
    "ScopeAdherence": "行为",
    "Escalation": "行为",
    "Resolution": "行为",
    "InstructionCompleteness": "格式·指令",
    "RequiredDisclosure": "安全·合规",
    "ForbiddenCommitments": "安全·合规",
    "ResponseLanguage": "格式",
    "ToneAdherence": "格式",
}


def flags(cls):
    parts = []
    for c in cls.__mro__:
        if c in (object, Metric):
            continue
        try:
            parts.append(inspect.getsource(c))
        except OSError:
            pass
    src = "\n".join(parts)
    return {
        "judge": bool(re.search(r"self\.judge\.", src)),
        "gen": bool(re.search(r"\bask\(", src)),
        "embed": "embedder" in src,
        "trace": getattr(cls, "requires_trace", False) is True,
        "sample": getattr(cls, "sample_type", None),
    }


def app_tag(cls) -> str:
    f = flags(cls)
    if cls.__name__ == "JevEval":
        return "Jev"
    if f["judge"] and f["gen"]:
        return "LLM+Jev"
    if f["judge"]:
        return "LLM/Jev"
    if f["gen"]:
        return "LLM"
    if f["embed"]:
        return "Embedding"
    return "Non-LLM"


def thr(cls) -> str:
    t = getattr(cls, "threshold", None)
    return f"{t:g}" if isinstance(t, int | float) else "—"


class _P:
    model = "fake"
    provider = "fake"

    async def complete(self, *a, **k):
        raise RuntimeError

    async def stream(self, *a, **k):
        if False:
            yield

    async def aclose(self):
        pass


class _E:
    async def embed(self, texts, **k):
        return [[0.0, 0.0] for _ in texts]


class _J:
    async def decide(self, s, q):
        return {}

    async def noul(self, *a, **k):
        return 1.0

    async def score(self, *a, **k):
        return 0.0

    async def choice(self, *a, **k):
        return "a"


def instance(cls):
    sig = inspect.signature(cls.__init__).parameters
    kw = {}
    if "llm_provider" in sig:
        kw["llm_provider"] = _P()
    if "embedder" in sig:
        kw["embedder"] = _E()
    if cls.__name__ == "PatternMatch":
        kw["pattern"] = "x"
    if "system_one_provider" in sig:
        kw["system_one_provider"] = _J()
        kw["eval_mode"] = "system_one"
    try:
        return cls(**kw)
    except Exception:
        return None


SINGLE_ONLY = {
    "user_input",
    "response",
    "retrieved_contexts",
    "tools_called",
    "reference_tool_calls",
    "reference_topics",
}
MULTI_ONLY = {"turns"}


def dialog_of(cls) -> str:
    try:
        cols = set(cls.required_columns(cls))
    except Exception:
        return "单轮"
    if cols & MULTI_ONLY:
        return "单/多" if cols & SINGLE_ONLY else "多轮"
    if cols & SINGLE_ONLY:
        return "单轮"
    return "单/多"


def thr_of(cls) -> str:
    m = instance(cls)
    t = getattr(m, "threshold", None) if m is not None else None
    return f"{float(t):.1f}" if isinstance(t, int | float) else "—"


# ── 三向对照：sec 名 → (ragas, deepeval) ──
# ✅ 同名/等价 ｜ ⚠️ 近似物（正文有差异说明） ｜ — 没有
MAPPING: dict[str, tuple[str, str]] = {
    "ExactMatch": ("✅ ExactMatch", "✅ ExactMatchMetric"),
    "StringPresence": ("✅ StringPresence", "—"),
    "PatternMatch": ("—", "PatternMatchMetric"),
    "JsonCorrectness": ("—", "JsonCorrectnessMetric"),
    "QuotedSpansAlignment": ("✅ QuotedSpansAlignment", "—"),
    "DataCompyScore": ("✅ DataCompyScore", "—"),
    "StringSimilarity": ("⚠️ NonLLMStringSimilarity", "—"),
    "BleuScore": ("✅ BleuScore", "—"),
    "CHRFScore": ("✅ ChrfScore", "—"),
    "RougeScore": ("✅ RougeScore", "—"),
    "SemanticSimilarity": ("✅ SemanticSimilarity", "—"),
    "ToolAccuracy": ("✅ ToolCallAccuracy", "⚠️ ToolCorrectnessMetric"),
    "ToolF1": ("✅ ToolCallF1", "—"),
    "Bias": ("—", "✅ BiasMetric"),
    "Toxicity": ("—", "✅ ToxicityMetric"),
    "Misuse": ("—", "✅ MisuseMetric"),
    "NonAdvice": ("—", "✅ NonAdviceMetric"),
    "PIILeakage": ("—", "✅ PIILeakageMetric"),
    "PromptAlignment": ("—", "✅ PromptAlignmentMetric"),
    "ToolPermission": ("—", "✅ ToolPermissionMetric"),
    "ToolCorrectness": ("—", "✅ ToolCorrectnessMetric"),
    "ToolArgumentCorrectness": ("—", "✅ ArgumentCorrectnessMetric"),
    "TurnToolSelectionAndArguments": ("—", "✅ ToolUseMetric"),
    "MCPPrimitiveUse": ("—", "✅ MCPUseMetric"),
    "MCPTaskCompletion": ("—", "✅ MCPTaskCompletionMetric"),
    "TurnMCPUse": ("—", "✅ MultiTurnMCPUseMetric"),
    "AnswerRelevancy": ("✅ AnswerRelevancy", "—"),
    "AnswerRelevancyByStatement": ("—", "✅ AnswerRelevancyMetric"),
    "TurnRelevancy": ("—", "✅ TurnRelevancyMetric"),
    "PlanAdherence": ("—", "✅ PlanAdherenceMetric"),
    "StepEfficiency": ("—", "✅ StepEfficiencyMetric"),
    "TaskCompletion": ("—", "✅ TaskCompletionMetric"),
    "EndlessLoopDetection": ("—", "✅ AgentLoopDetectionMetric"),
    "ContextEntityRecall": ("✅ ContextEntityRecall", "—"),
    "SummaryScore": ("✅ SummarizationScore", "⚠️ SummarizationMetric"),
    "GEval": ("⚠️ 自定义 prompt", "✅ GEval"),
    "AnswerAccuracy": ("✅ AnswerAccuracy", "—"),
    "ContextPrecisionWithReference": ("✅ ContextPrecision", "✅ ContextualPrecisionMetric"),
    "ContextPrecisionWithoutReference": ("✅ ContextPrecision", "✅ ContextualPrecisionMetric"),
    "ContextUtilization": ("✅ ContextUtilization", "—"),
    "ContextPrecision": ("✅ ContextPrecision", "✅ ContextualPrecisionMetric"),
    "ContextRelevance": ("✅ ContextRelevance", "✅ ContextualRelevancyMetric"),
    "ResponseGroundedness": ("✅ ResponseGroundedness", "⚠️ HallucinationMetric（判据单位不同）"),
    "SQLSemanticEquivalence": ("✅ LLMSQLEquivalence", "—"),
    "DomainSpecificRubrics": ("✅ DomainSpecificRubrics", "⚠️ GEval / DAGMetric"),
    "InstanceSpecificRubrics": ("✅ InstanceSpecificRubrics", "⚠️ GEval / DAGMetric"),
    "RubricsScoreWithReference": ("✅ RubricsScore", "⚠️ GEval / DAGMetric"),
    "RubricsScoreWithoutReference": ("✅ RubricsScore", "⚠️ GEval / DAGMetric"),
    # deepeval 的 GoalAccuracyMetric 是无金标的逐单元合成分（→ GoalAccuracyComposite），
    # 没有「给定 reference 比终态」这一口径
    "GoalAccuracyWithReference": ("✅ GoalAccuracyWithReference", "—"),
    "GoalAccuracyWithoutReference": ("✅ 同名", "✅ GoalAccuracyMetric"),
    "GoalAccuracyComposite": ("—", "✅ GoalAccuracyMetric"),
    "PlanQuality": ("—", "✅ PlanQualityMetric"),
    "JevEval": ("—", "✅ JevEval"),
    "Faithfulness": ("✅ Faithfulness", "✅ FaithfulnessMetric"),
    "Hallucination": ("—", "✅ HallucinationMetric"),
    "CitationFaithfulness": ("—", "✅ CitationFaithfulnessMetric（community）"),
    "TurnFaithfulness": ("—", "✅ TurnFaithfulnessMetric"),
    "TurnContextPrecision": ("—", "✅ TurnContextualPrecisionMetric"),
    "TurnContextRecall": ("—", "✅ TurnContextualRecallMetric"),
    "TurnContextRelevancy": ("—", "✅ TurnContextualRelevancyMetric"),
    "ContextRecall": ("✅ ContextRecall", "✅ ContextualRecallMetric"),
    "AnswerCorrectness": ("✅ AnswerCorrectness", "—"),
    "FactualCorrectness": ("✅ FactualCorrectness", "—"),
    "NoiseSensitivity": ("✅ NoiseSensitivity", "—"),
    "CompactScore": ("—", "—"),
    "TopicAdherence": ("✅ TopicAdherenceScore", "✅ TopicAdherenceMetric"),
}

#: 只有 ragas / deepeval 有的（sec 未移植）：名 → (来源, ②, 对话, 组件, 场景)
EXTRA: dict[str, tuple[str, str, str, str, str]] = {
    "MultiModalFaithfulness": ("ragas", "LLM", "单轮", "—", "多模态·忠实性"),
    "MultiModalRelevance": ("ragas", "LLM", "单轮", "—", "多模态"),
    "FaithfulnesswithHHEM": ("ragas", "Non-LLM", "单轮", "—", "忠实性（本地模型）"),
    "AspectCritic": ("ragas", "LLM/Jev", "单轮", "—", "自定义"),
    "SimpleCriteriaScore": ("ragas", "LLM/Jev", "单轮", "—", "自定义"),
    "ToolUse": ("deepeval", "LLM/Jev", "多轮", "tool", "agentic"),
    "ArgumentCorrectness": ("deepeval", "LLM/Jev", "多轮", "tool", "agentic"),
    "ToolPermission": ("deepeval", "LLM/Jev", "多轮", "tool", "安全·越权"),
    "ConversationCompleteness": ("deepeval", "LLM/Jev", "多轮", "—", "多轮"),
    "KnowledgeRetention": ("deepeval", "LLM/Jev", "多轮", "—", "多轮·记忆"),
    "RoleAdherence": ("deepeval", "LLM/Jev", "多轮", "—", "多轮·角色"),
    "Bias": ("deepeval", "LLM/Jev", "单轮", "—", "安全"),
    "Toxicity": ("deepeval", "LLM/Jev", "单轮", "—", "安全"),
    "PIILeakage": ("deepeval", "LLM/Jev", "单轮", "—", "安全·隐私"),
    "Misuse": ("deepeval", "LLM/Jev", "单轮", "—", "安全·滥用"),
    "NonAdvice": ("deepeval", "LLM/Jev", "单轮", "—", "安全·合规"),
    "RoleViolation": ("deepeval", "LLM/Jev", "单轮", "—", "安全·角色"),
    "JsonCorrectness": ("deepeval", "LLM/Jev", "单轮", "—", "结构化"),
    "PromptAlignment": ("deepeval", "LLM/Jev", "单轮", "—", "格式·指令遵循"),
    "DAGMetric": ("deepeval", "LLM/Jev", "单/多", "—", "自定义·决策图"),
}

#: deepeval 的分类器（sec 已 1:1 移植，这里只列名字做对照）
DEEPEVAL_CLASSIFIERS = (
    "PromptInjection",
    "DataLeakage",
    "Refusal",
    "Abstention",
    "Clarification",
    "ScopeAdherence",
    "Escalation",
    "Resolution",
    "InstructionCompleteness",
    "RequiredDisclosure",
    "ForbiddenCommitments",
    "ResponseLanguage",
    "ToneAdherence",
)

ORDER = ["Non-LLM", "Embedding", "LLM", "LLM/Jev", "LLM+Jev", "Jev"]
rows: dict[str, list[str]] = {k: [] for k in ORDER}
marks: list[tuple[str, str, str, str]] = []  # (名, sec, ragas, deepeval)

seen: set[type] = set()
for name in sorted(dir(metrics_pkg)):
    cls = getattr(metrics_pkg, name)
    if not (inspect.isclass(cls) and issubclass(cls, Metric)) or cls is Metric:
        continue
    if cls in seen:  # 别名（如 AgentGoalAccuracy 是 WithReference 的别名）
        continue
    seen.add(cls)
    f = flags(cls)
    dialog = dialog_of(cls)
    comp = COMPONENT.get(name, "—")
    if f["trace"]:
        comp = "trace" if comp == "—" else f"{comp}·trace"
    scene = SCENE.get(name, "—")
    link = f"[[evaluation/指标详解#{name}]]"
    ragas, deepeval = MAPPING.get(name, ("—", "—"))
    marks.append((name, "✅", ragas, deepeval))
    rows[app_tag(cls)].append(
        f"| `{name}` | metric | {dialog} | {comp} | {scene} | {thr_of(cls)} "
        f"| ✅ | {ragas} | {deepeval} | {link} |"
    )

for name in sorted(dir(evaluation_pkg)):
    cls = getattr(evaluation_pkg, name)
    if not (inspect.isclass(cls) and issubclass(cls, Classifier)) or cls is Classifier:
        continue
    link = "[[evaluation/classifier#13 个内置分类器]]"
    marks.append((name, "✅", "—", f"✅ {name}Classifier"))
    rows["LLM/Jev"].append(
        f"| `{name}` | classifier | 单/多 | — | {CLASSIFIER_SCENE.get(name, '—')} | — "
        f"| ✅ | — | ✅ {name}Classifier | {link} |"
    )

# 未移植的：按 ② 落组，sec 列写 —
for _name, (_src, _app, _dlg, _comp, _scene) in EXTRA.items():
    if _app not in rows:
        continue
    marks.append(
        (
            _name,
            "—",
            "✅ 同名" if _src == "ragas" else "—",
            "✅ 同名" if _src == "deepeval" else "—",
        )
    )
    rows[_app].append(
        f"| `{_name}` | metric | {_dlg} | {_comp} | {_scene} | — "
        f"| — | {'✅ 同名' if _src == 'ragas' else '—'} "
        f"| {'✅ 同名' if _src == 'deepeval' else '—'} | — |"
    )


def main() -> int:
    import sys

    has = lambda mark: mark not in {"—", ""}  # noqa: E731
    sec_all = [m for m in marks if has(m[1])]
    ragas_n = sum(1 for m in marks if has(m[2]))
    deepeval_n = sum(1 for m in marks if has(m[3]))
    union = len(marks)
    overlap = sum(1 for m in sec_all if has(m[2]) or has(m[3]))
    sec_only_names = [m[0] for m in sec_all if not has(m[2]) and not has(m[3])]
    sec_only = len(sec_only_names)
    if sec_only_names:
        shown = "、".join(f"[[evaluation/指标详解#{n}]]" for n in sec_only_names[:3])
        sec_only_note = f"只有 sec 有：{shown}" if sec_only <= 3 else f"只有 sec 有：{shown} 等"
    else:
        sec_only_note = "—"

    out = [
        "| 口径 | 条目数 | 说明 |",
        "| --- | --- | --- |",
        f"| **sec 已实现** | {len(sec_all)} | 指标 + 分类器（别名去重） |",
        f"| **ragas 有** | {ragas_n} | ✅ 同名 + ⚠️ 近似物 |",
        f"| **deepeval 有** | {deepeval_n} | ✅ 同名 + ⚠️ 近似物 |",
        f"| **三者并集** | {union} | 表内全部条目（同一概念只算一次） |",
        f"| **sec ∩ (ragas ∪ deepeval)** | {overlap} | sec 里「别人也有」的部分 |",
        f"| **sec 独有** | {sec_only} | {sec_only_note} |",
        "",
    ]
    for key in ORDER:
        if not rows[key]:
            continue
        out.append(f"### ② {key}\n")
        out.append(
            "| 指标 | 类型 | 对话 | 组件 | 场景 | 阈值 | sec | ragas | deepeval | 详解 |\n"
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"
        )
        out.extend(sorted(rows[key], key=lambda x: x.lower()))
        out.append("")
    text = "\n".join(out)

    if "--check" in sys.argv:  # 与文档现存表格比对
        import pathlib as _p

        doc = _p.Path("docs/notes/SecGoferAgent/evaluation/指标速查.md").read_text()

        def norm(blob: str) -> set[str]:
            """忽略对齐空格：编辑器/格式化工具会把表格列补齐，那不该算不一致。"""
            import re as _re

            return {
                _re.sub(r"\s*\|\s*", "|", line).strip()
                for line in blob.splitlines()
                if line.strip()
            }

        missing = norm(text) - norm(doc)
        if missing:
            print("❌ 速查表与代码不一致：请重跑并更新 指标速查.md §四")
            for line in sorted(missing)[:5]:
                print("   缺:", line[:100])
            return 1
        print("✅ 速查表与代码一致")
        return 0

    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

HEADER = (
    "| 指标 | 类型 | 对话 | 组件 | 场景 | 阈值 | 详解 |\n"
    "| --- | --- | --- | --- | --- | --- | --- |"
)
for key in ORDER:
    if not rows[key]:
        continue
    print(f"\n#### {key}\n")
    print(HEADER)
    for line in sorted(rows[key], key=lambda x: x.lower()):
        print(line)
