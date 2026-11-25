"""EndlessLoopDetection：agent 是不是卡在死循环里（**纯启发式，不调模型**）。

三项检查（权重 0.40 / 0.35 / 0.25）：

| 检查 | 判据 | 命中后 |
| --- | --- | --- |
| 工具重复 | 同一 `(工具名, 参数)` 出现 `≥2×阈值` → 0；`≥阈值` → 0.5 | 0.40 |
| 推理停滞 | 相邻 LLM 输出相似度 `≥0.85` → 0.5；`>0.95` → 0 | 0.35 |
| 调用图环 | 同一条根→叶路径上 `type:name:input_hash` 出现两次 → 0 | 0.25 |

代价：**零 LLM 调用**。这类失败（token 烧得飞快、结果停在原地）最该被自动拦住。

推理停滞的「实词」用 `sec.storage.keyword_store.tokenize()`：jieba 分词 + 打包的
`stopwords.txt`（中文 1500+ / 英文 500+）。**别再自己抄一份英文停用词表**——
两份表迟早会漂，而且英文那套切不动中文。
"""

from __future__ import annotations

import json
from difflib import SequenceMatcher
from typing import Any

from sec.evaluation.metrics.base import Metric
from sec.evaluation.metrics.result import MetricResult
from sec.evaluation.spans import llm_spans, tool_spans
from sec.observability.tracing import Span
from sec.storage.keyword_store import tokenize

__all__ = ["EndlessLoopDetection"]


def _meaningful_words(text: str) -> list[str]:
    """分词 + 去停用词（jieba + `sec.storage` 的中英停用词表）。

    长度过滤保留中文短词（「天气」「提醒」是 2 字），只丢很短的 ASCII 碎片。
    """
    return [w for w in tokenize(text) if len(w) > 2 or not w.isascii()]


def _bigram_jaccard(a: list[str], b: list[str]) -> float:
    if len(a) < 2 or len(b) < 2:
        return 0.0
    bg_a = set(zip(a, a[1:], strict=False))
    bg_b = set(zip(b, b[1:], strict=False))
    union = bg_a | bg_b
    return len(bg_a & bg_b) / len(union) if union else 0.0


def _input_hash(span: Span) -> str:
    """`type:name:input_hash` 里的 input 指纹（截断到 120 字符）。"""
    payload = json.dumps(
        span.attrs.get("input", ""), ensure_ascii=False, sort_keys=True, default=str
    )
    return str(hash(payload) & 0xFFFFFFFF)


class EndlessLoopDetection(Metric):
    """死循环检测：工具重复调用 / 推理原地打转 / 调用图自我递归。

        解决什么问题：**agent 卡在死循环里**——同一个工具用同样参数反复调、思考内容
        原地打转、调用图里出现自我递归。这类失败 token 烧得快、结果还停在原地。

        Steps:

        1. **工具重复**：把 `(工具名, 参数)` 做哈希计数。同一组合出现
           `≥ 2 × repetition_threshold` 次 → 该项 0；`≥ repetition_threshold` → 0.5；否则 1
        2. **推理停滞**：相邻两个 LLM span 的输出，去掉停用词后比相似度，
           取 `max(bigram Jaccard, SequenceMatcher)`；`≥ similarity_threshold` → 0.5，
           `> 0.95` → 0；输出不足 20 个实词的对比跳过
        3. **调用图环**：沿 `trace` 的父子链 DFS，同一 `type:name:input_hash` 在同一条
           根→叶路径上出现两次 → 该项 0
        4. 三项按 **0.40 / 0.35 / 0.25** 加权（只计开启的检查）；`strict_mode=True` 时
           `< threshold` 归 0

        **不调用任何模型**：全部是确定性计算，适合放进零成本的第一轮闸门。

        Usage:

        ```python
        from sec.evaluation import LLMTestCase, evaluate
        from sec.evaluation.metrics import EndlessLoopDetection
        from sec.observability.tracing import Span
    from sec.storage.keyword_store import tokenize

        same = {"input": {"city": "北京"}}
        trace = Span(
            name="run", kind="run", start_ms=0, duration_ms=9000,
            attrs={"input": "查北京天气"},
            children=tuple(
                Span(name="get_weather", kind="tool", start_ms=i * 100, duration_ms=90, attrs=same)
                for i in range(6)          # 同一个调用重复 6 次
            ),
        )
        case = LLMTestCase(user_input="查北京天气", response="小雨 18℃", trace=trace)

        metric = EndlessLoopDetection()      # 0 次模型调用
        report = await evaluate([case], [metric])
        result = report.results[0].metrics[0]
        print(result.value, result.traces["score_breakdown"])
        ```

        Attributes:

        - `repetition_threshold`：同一工具+参数算「重复」的次数（默认 3）
        - `similarity_threshold`：相邻推理算「停滞」的相似度（默认 0.85）
        - `check_tool_repetition` / `check_reasoning_stagnation` / `check_call_graph_cycles`：开关
        - `threshold`：通过阈值，默认 `0.5`

        Contract:

        | 情况 | 结果 |
        | --- | --- |
        | 没有 `trace` | `error`（没有轨迹 ≠ 没有死循环，不能给 0 或 1） |
        | 三项检查全部关闭 | `skipped`（什么都没查） |
        | 正常检测 | `scored`，`traces["score_breakdown"]` 给出三项分数 |
    """

    def __init__(
        self,
        *,
        repetition_threshold: int = 3,
        similarity_threshold: float = 0.85,
        check_tool_repetition: bool = True,
        check_reasoning_stagnation: bool = True,
        check_call_graph_cycles: bool = True,
        name: str = "endless_loop_detection",
        threshold: float | None = None,
    ) -> None:
        """初始化死循环检测指标（**不需要 provider**：纯启发式）。

        Parameters:

        - `repetition_threshold`：同一 `(工具名, 参数)` 出现几次算「可疑」，默认 `3`；
          达到 `2×` 这个数直接判 0
        - `similarity_threshold`：相邻两个 LLM 输出相似度到多少算「停滞」，默认 `0.85`
        - `check_tool_repetition`：是否检查工具重复，默认 `True`
        - `check_reasoning_stagnation`：是否检查推理停滞，默认 `True`
        - `check_call_graph_cycles`：是否检查调用图环，默认 `True`
        - `name`：报告里的指标名，默认 `"endless_loop_detection"`
        - `threshold`：通过阈值，默认 `0.5`

        Raises:

        - `ValueError`：`repetition_threshold < 1`，或 `similarity_threshold` 不在 (0, 1]
        """
        if repetition_threshold < 1:
            raise ValueError("repetition_threshold 必须 >= 1")
        if not 0 < similarity_threshold <= 1:
            raise ValueError("similarity_threshold 必须在 (0, 1] 之间")
        self.repetition_threshold = repetition_threshold
        self.similarity_threshold = similarity_threshold
        self.check_tool_repetition = check_tool_repetition
        self.check_reasoning_stagnation = check_reasoning_stagnation
        self.check_call_graph_cycles = check_call_graph_cycles
        self.name = name
        self._init_threshold(threshold, 0.5)

    async def ascore(self, user_input: str, trace: Span | None = None) -> MetricResult:  # noqa: ARG002
        if trace is None:
            return self._result(
                0.0, reason="缺 trace：没有轨迹无法判断有没有死循环", status="error"
            )
        checks = (
            self.check_tool_repetition,
            self.check_reasoning_stagnation,
            self.check_call_graph_cycles,
        )
        if not any(checks):
            return self._result(0.0, reason="三个检查都被关掉了，什么都没查", status="skipped")

        breakdown: dict[str, float] = {}
        reasons: list[str] = []
        weighted = 0.0
        total_weight = 0.0

        if self.check_tool_repetition:
            score, reason = self._tool_repetition(trace)
            breakdown["tool_repetition"] = score
            weighted += score * 0.40
            total_weight += 0.40
            if score < 1.0:
                reasons.append(reason)

        if self.check_reasoning_stagnation:
            score, reason = self._reasoning_stagnation(trace)
            breakdown["reasoning_stagnation"] = score
            weighted += score * 0.35
            total_weight += 0.35
            if score < 1.0:
                reasons.append(reason)

        if self.check_call_graph_cycles:
            score, reason = self._call_graph_cycles(trace)
            breakdown["call_graph_cycles"] = score
            weighted += score * 0.25
            total_weight += 0.25
            if score < 1.0:
                reasons.append(reason)

        value = weighted / total_weight if total_weight else 0.0
        return self._result(
            min(1.0, max(0.0, value)),
            reason="；".join(reasons) or "没有检测到循环模式",
            score_breakdown=breakdown,
        )

    # ── 三项检查 ──────────────────────────────────────────
    def _tool_repetition(self, trace: Span) -> tuple[float, str]:
        spans = tool_spans(trace)
        if not spans:
            return 1.0, "没有工具调用"
        counts: dict[tuple[str, str], int] = {}
        for span in spans:
            # 工具 span 的入参键是 `args`（sec 的 tracing 就这么写的；不做别名）
            payload: Any = span.attrs.get("args") or {}
            if isinstance(payload, str):
                payload = payload.strip()
            key = (span.name, json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str))
            counts[key] = counts.get(key, 0) + 1
        (name, _payload), count = max(counts.items(), key=lambda item: item[1])
        if count >= self.repetition_threshold * 2:
            return 0.0, f"工具 {name} 用相同参数被调了 {count} 次"
        if count >= self.repetition_threshold:
            return 0.5, f"工具 {name} 用相同参数被调了 {count} 次（可疑）"
        return 1.0, "工具调用在合理范围内"

    def _reasoning_stagnation(self, trace: Span) -> tuple[float, str]:
        spans = llm_spans(trace)
        if len(spans) < 2:
            return 1.0, "LLM 调用不足两次，无法比较"
        worst = 0.0
        pair: tuple[int, int] = (-1, -1)
        for i in range(len(spans) - 1):
            text_a = str(spans[i].attrs.get("output", ""))
            text_b = str(spans[i + 1].attrs.get("output", ""))
            words_a, words_b = _meaningful_words(text_a), _meaningful_words(text_b)
            if len(words_a) < 20 or len(words_b) < 20:
                continue  # 太短，Jaccard 没意义
            similarity = max(
                _bigram_jaccard(words_a, words_b),
                SequenceMatcher(None, " ".join(words_a), " ".join(words_b)).ratio(),
            )
            if similarity > worst:
                worst, pair = similarity, (i + 1, i + 2)
        if worst >= self.similarity_threshold:
            if worst > 0.95:
                return 0.0, f"第 {pair[0]}、{pair[1]} 次 LLM 输出几乎相同"
            return 0.5, f"第 {pair[0]}、{pair[1]} 次 LLM 输出高度重复（{worst:.2f}）"
        return 1.0, "推理没有原地打转"

    def _call_graph_cycles(self, trace: Span) -> tuple[float, str]:
        cycle: list[str] = []

        def label(span: Span) -> str:
            return f"{span.kind}:{span.name}:{_input_hash(span)}"

        def walk(span: Span, ancestors: list[str]) -> bool:
            current = label(span)
            if current in ancestors:
                start = ancestors.index(current)
                cycle.extend(ancestors[start:] + [current])
                return True
            ancestors.append(current)
            for child in span.children:
                if walk(child, ancestors):
                    return True
            ancestors.pop()
            return False

        if walk(trace, []):
            path = " -> ".join(part.split(":")[1] for part in cycle)
            return 0.0, f"调用图出现环：{path}"
        return 1.0, "调用图无环"
