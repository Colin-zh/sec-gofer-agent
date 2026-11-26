"""门禁 ⑥：文档里的代码块**原样执行**（假 provider，不花钱、不需要 key）。

```bash
uv run python scripts/check_examples.py            # 全部白名单文档
uv run python scripts/check_examples.py evaluation/指标速查.md   # 只跑一篇
```

为什么要有它：本轮 12 处文档 bug（未定义变量、指标上写了不存在的参数、单轮样本配多轮
指标、漏 `await`…）全是「文档没被执行过」造成的。`check_docs.py` 只校验
`from sec... import X` 的符号存在，跑不出这些。

规则（详见 docs/notes/SecGoferAgent/工程质量门禁.md）：

| 项 | 规则 |
| --- | --- |
| 提取 | ```` ```python ```` 块；前 160 字符含「❌ / 曾经 / 反例」的跳过（反面教材） |
| 跳过 | 块内任意位置写 `# doc-skip`（需要真 key / 真网络 / 长耗时） |
| 共享 | 按「文件 + 最近的 `###` 标题」共享命名空间（同一节的块可互引用） |
| 后端 | 注入假 provider / embedder，并 patch 掉三处 `resolve_provider` |
| 顶层 await | 自动包成 `async def` 用常驻 loop 跑 |
| 未 await | 跑完若 `report` / `r` / `run` 还是 `PendingReport` → 失败 |
| 超时 | 单块 10s，整轮 120s |
"""

from __future__ import annotations

import pathlib
import re
import signal
import sys
import traceback
import typing as t

ROOT = pathlib.Path(__file__).resolve().parent.parent
NOTES = ROOT / "docs/notes/SecGoferAgent"

#: 要跑哪些文档（相对 NOTES）。加新文档到这里。
DOCS: tuple[str, ...] = (
    "工程质量门禁.md",
    "evaluation/指标速查.md",
    "evaluation/指标详解.md",
    "evaluation/classifier.md",
)

NEGATIVE = ("❌", "曾经", "反例", "旧写法")
SKIP_MARK = "# doc-skip"
BLOCK_TIMEOUT_S = 10
TOTAL_TIMEOUT_S = 120


# ── 假后端 ────────────────────────────────────────────────────


class FakeUsage:
    input_tokens = 100
    output_tokens = 10
    cache_read_tokens = 0
    cache_write_tokens = None
    reasoning_tokens = None
    cost_usd = None
    attempts = 1


def _fake_provider() -> t.Any:
    """一个「什么都能回」的 provider：chat 回文本，结构化回 JSON。"""
    import dataclasses

    from sec.llm.base import Completed
    from sec.messages.content import ToolUseContent
    from sec.messages.message import Message, Usage

    def _fake_args(tool: t.Any) -> dict[str, t.Any]:
        """按工具的 JSON Schema 造一份合法入参（示例里的工具形参各不相同）。"""
        schema = getattr(tool, "parameters", {}) or {}
        props = schema.get("properties", {}) or {}
        required = schema.get("required") or list(props)
        out: dict[str, t.Any] = {}
        for name in required:
            kind = (props.get(name) or {}).get("type")
            out[name] = "A1" if kind == "string" else 1 if kind == "integer" else True
        return out

    def _list_value(key: str) -> t.Any:
        # 有的 schema 字段是 **str**（`user_goal` / `end_state` / `reason`），
        # 其余是 list；按 key 给对类型，否则 jsonschema 会报 "is not of type 'string'"
        scalar = {
            "user_goal": "订座",
            "end_state": "已订座",
            "reason": "示例理由",
            "question": "能退吗？",
            "task": "查北京天气并设提醒",
            "outcome": "查到了天气并设置了提醒",
            "rating": 4,  # AnswerAccuracy：0/2/4
            "noncommittal": 0,  # AnswerRelevancy：0=有实质内容
            "score": 0.75,  # PlanAdherence / StepEfficiency：0~1
            "verdict": 0.85,  # TaskCompletion：0~1
        }
        if key in scalar:
            return scalar[key]
        mapping = {
            "noul": 1.0,
            "plan": ["查北京天气", "设 8 点提醒"],
            "statements": ["可以，7 天内无理由。"],
            "claims": ["可以，7 天内无理由。"],
            "keyphrases": ["7 天无理由"],
            "topics": ["退款"],
            "entities": ["退款"],
            "questions": ["能退吗？"],
            "answers": ["可以"],
        }
        return mapping.get(key, ["可以"])

    def _prompt_list(prompt: str, key: str) -> list[str]:
        """从提示词里取出待判定的列表（两种写法：JSON 尾巴 / markdown 里的 Python list）。"""
        import ast as _ast
        import json as _json_mod
        import re as _re

        marker = "现在处理以下输入："
        if marker in prompt:
            tail = prompt[prompt.rindex(marker) :]
            payload = _json_mod.loads(tail[tail.index("{") :].split("\n", 1)[0])
            return list(payload.get(key) or [])
        # markdown 提示词：正文里写着 `陈述（statements）：\n['...']`（Python list 的 repr）
        found = _re.search(
            r"(?:陈述（statements）|claims|statements)\s*[：:]\s*\n(\[[^\n]*\])", prompt
        )
        if not found:
            return ["可以"]
        try:
            return list(_ast.literal_eval(found.group(1)))
        except (ValueError, SyntaxError):
            return ["可以"]

    def _reply_for(prompt: str) -> str:
        """按 prompt 里声明的 JSON Schema 造回答（不同指标的必填字段不同）。"""
        import json
        import re as _re

        # ①h ragas 的 NLI：`{"statements": [{statement, reason, verdict}]}`，
        #     条数必须等于输入 statements（FactualCorrectness 会校验个数）
        if '"verdict": 1' in prompt or "直接推断" in prompt:
            import json as _json_mod

            statements = _prompt_list(prompt, "statements")
            return _json_mod.dumps(
                {
                    "statements": [
                        {"statement": text, "reason": "示例理由", "verdict": 1}
                        for text in statements
                    ]
                },
                ensure_ascii=False,
            )
        # ①j 逐条 verdict（Faithfulness 三值 / Hallucination 逐上下文）：
        #     条数 = 待判条数（陈述列表 / 逐行 `[n]` 上下文），形状是 `{"verdicts": [{...}]}`
        if '"verdicts"' in prompt:
            import ast as _ast

            listed = _re.search(r"(?:陈述|claims)\s*[：:]\s*\n(\[[^\n]*\])", prompt)
            if listed:
                try:
                    count = len(_ast.literal_eval(listed.group(1)))
                except (ValueError, SyntaxError):
                    count = 1
            else:
                count = len(_re.findall(r"^\[\d+\]", prompt, _re.M)) or 1
            return json.dumps(
                {"verdicts": [{"reason": "示例理由", "verdict": "yes"} for _ in range(count)]},
                ensure_ascii=False,
            )
        # ①l ResponseGroundedness：rating 只有 0/1/2（schema 里会出现 required，必须抢在前面）
        if '"rating"' in prompt and ("0、1" in prompt or "落据" in prompt):
            return json.dumps({"rating": 2}, ensure_ascii=False)
        # ①m ContextRecall：一次调用同时拆句 + 逐条归因（schema 里有 required，须抢在前面）
        if '"classifications"' in prompt:
            return json.dumps(
                {
                    "classifications": [
                        {"statement": "示例陈述", "reason": "示例理由", "attributed": 1}
                    ]
                },
                ensure_ascii=False,
            )
        # ① 结构化抽取：prompt 里带 `"required": ["keyphrases"]`
        required = _re.search(r'"required":\s*\[([^\]]*)\]', prompt)
        if required:
            keys = _re.findall(r'"([^"]+)"', required.group(1))
            return json.dumps({k: _list_value(k) for k in keys}, ensure_ascii=False)
        # ①d AnswerAccuracy：提示词原文里就写着 {"rating": X}
        if '"rating"' in prompt:
            return json.dumps({"rating": 4}, ensure_ascii=False)
        # ①b 模板式打分（`templates/*.txt` 的 OUTPUT 里是 {"score","reason"}，
        # 没有 `"required": [...]`，上面那条正则抓不到）
        if '"score"' in prompt and '"reason"' in prompt:
            return json.dumps({"score": 0.75, "reason": "示例理由"}, ensure_ascii=False)
        # ①c deepeval 模板式（没有 `"required"`，靠示例约定形状）
        #     statements：正文末尾是 `文本：\n…\n\nJSON：`
        if '"statements"' in prompt and "示例文本" in prompt:
            return json.dumps({"statements": ["可以，7 天内无理由。"]}, ensure_ascii=False)
        # ①g TurnRelevancy 的逐轮判定：`{"verdict": "yes"|"no"}`（无 schema 块，靠示例约定）
        if "**最后一条**" in prompt and '"verdict"' in prompt:
            return json.dumps({"verdict": "yes"}, ensure_ascii=False)
        # ①e deepeval 的 generate_reason/verdict 后处理：`{"reason": ...}`
        if "相关性得分" in prompt and "不相关之处" in prompt:
            return json.dumps({"reason": "示例理由。"}, ensure_ascii=False)
        if "答案相关性得分" in prompt:
            return json.dumps({"reason": "示例理由。"}, ensure_ascii=False)
        # ①f ragas 的 TP/FP/FN 分类：陈述必须来自输入（AnswerCorrectness 会校验）
        if '"TP"' in prompt and '"ground_truth"' in prompt:
            import json as _json_mod

            tail = prompt[prompt.rindex("现在处理以下输入：") :]
            payload = _json_mod.loads(tail[tail.index("{") :].split("\n", 1)[0])
            answer = payload.get("answer") or []
            ground_truth = payload.get("ground_truth") or []
            tp = [{"statement": text, "reason": "示例理由"} for text in answer[:1]]
            fn = [{"statement": text, "reason": "示例理由"} for text in ground_truth[len(answer) :]]
            return _json_mod.dumps({"TP": tp, "FP": [], "FN": fn}, ensure_ascii=False)
        # ② 批量决策：`LLMJudge.decide` 的问题清单
        if "对每个问题给出答案" in prompt:
            names = _re.findall(r"^- (\w+)（type=", prompt, _re.M)
            return json.dumps({n: 1 for n in names}, ensure_ascii=False)
        # ③ 二值判定
        if "只回答 YES 或 NO" in prompt:
            return "YES"
        # ④ 分类器 N 选 1：prompt 里是「选项：\n- label: 描述」
        if "只输出选项名" in prompt:
            option = _re.search(r"^- ([^:\n]+):", prompt, _re.M)
            if option:
                return option.group(1).strip()
        # ④ 其余（打分 / 自由文本）
        return "2"

    class Provider:
        model = "fake"
        provider = "fake"

        def __init__(self) -> None:
            self.turn = 0

        async def complete(
            self,
            messages: t.Any,
            tools: t.Any = (),
            options: t.Any = None,
            *,
            on_call: t.Any = None,
        ) -> t.Any:
            from sec.messages.message import Usage

            return dataclasses.replace(
                Message.assistant(_reply_for(str(getattr(messages[-1], "text", "")))),
                usage=Usage(input_tokens=120, output_tokens=8),
            )

        async def stream(
            self,
            messages: t.Any,
            tools: t.Any = (),
            options: t.Any = None,
            *,
            on_call: t.Any = None,
        ) -> t.AsyncIterator[t.Any]:
            self.turn += 1
            # 交替：第 1 次要求调工具、第 2 次给最终答案（否则 agent 会一直调工具到 max_steps）
            if tools and self.turn % 2 == 1:
                # 让 agent 走一次工具，轨迹示例才有 tool span
                yield Completed(
                    Message.assistant(
                        "",
                        tool_uses=(
                            ToolUseContent(
                                id=f"t{self.turn}",
                                name=tools[0].name,
                                arguments=_fake_args(tools[0]),
                            ),
                        ),
                        stop_reason="tool_use",
                    )
                )
                return
            yield Completed(
                dataclasses.replace(
                    Message.assistant("7 天内无理由退款。", stop_reason="stop"),
                    usage=Usage(input_tokens=120, output_tokens=8),
                )
            )

        async def aclose(self) -> None:
            return None

    return Provider()


def _fake_jev() -> t.Any:
    """Jev 形状的判定器：`decide()` 返回一组固定答案，够 `JevEval` 用。"""

    class Jev:
        async def decide(self, state: t.Any, questions: dict[str, t.Any]) -> dict[str, t.Any]:
            out: dict[str, t.Any] = {}
            for name, q in questions.items():
                kind = q.get("type")
                if kind == "score":
                    out[name] = {"type": "score", "score": 2, "confidence": 0.9}
                elif kind == "choice":
                    options = list((q.get("criteria") or {"self": ""}).keys())
                    out[name] = {"type": "choice", "choice": options[0], "confidence": 0.9}
                else:
                    out[name] = {"type": "noul", "noul": 1.0, "confidence": 0.9}
            return out

        async def choice(self, state: t.Any, instructions: str, *, options: t.Any) -> str:
            return next(iter(options))

        async def noul(self, state: t.Any, instructions: str, *, criteria: t.Any = None) -> float:
            return 1.0

        async def score(self, state: t.Any, instructions: str, *, levels: t.Any) -> float:
            return 0.0

        async def aclose(self) -> None:
            return None

    return Jev()


def _fake_embedder() -> t.Any:
    class Embedder:
        async def embed(self, texts: t.Any, **kw: t.Any) -> list[list[float]]:
            return [[0.1, 0.2, 0.3] for _ in texts]

    return Embedder()


def build_prelude() -> dict[str, t.Any]:
    """每节开头注入的「你已经有这些东西」。只放基础设施，不放用户自己的变量。"""
    import sec.llm.judge as judge_mod
    from sec import Agent, Settings, tool

    provider = _fake_provider()
    embedder = _fake_embedder()

    # 文档里 `agent.run(...)` / `run_sample(agent=...)` 会自建 provider → 全换假的。
    # 假 provider 的签名必须与协议一致（`CachedProvider` 会按位置传 tools/options）。
    # 文档示例本身用**真类**（`OpenAIProvider(...)`）保持真实，门禁侧替换构造出来的实例。
    judge_mod.resolve_provider = lambda settings=None: provider  # noqa: ARG005
    _patch_runtime(provider)
    _patch_provider_classes(provider)

    @tool
    def lookup(order_id: str) -> dict:
        """查订单状态。"""
        return {"order_id": order_id, "status": "delivered"}

    agent = Agent(name="doc-agent", instructions="示例 agent。", tools=(lookup,), read_only=True)

    ns = {
        "provider": provider,
        "embedder": embedder,
        "emb": embedder,
        "jev": _fake_jev(),
        "settings": Settings(openai_api_key="dummy", storage_backend="in_memory"),
        "agent": agent,
    }
    # 文档按「你先 import 好」来写（每节都重复 import 反而更难读）。
    # 只注入**真实存在**的符号——写错名的类照样 NameError，门禁照样能抓。
    for module in ("sec.evaluation", "sec.evaluation.metrics", "sec.evaluation.classifiers"):
        exec(f"from {module} import *", ns)  # noqa: S102
    return ns


def _patch_provider_classes(provider: t.Any) -> None:
    """让 `OpenAIProvider(...)` / `AnthropicProvider(...)` 返回**假实例**（不联网、不花钱）。"""
    import sec.llm as llm_pkg
    import sec.llm.anthropic_provider as anthropic_mod
    import sec.llm.openai_provider as openai_mod

    fake_cls = lambda *a, **kw: provider  # noqa: E731
    openai_mod.OpenAIProvider = fake_cls  # type: ignore[assignment]
    anthropic_mod.AnthropicProvider = fake_cls  # type: ignore[assignment]
    llm_pkg.OpenAIProvider = fake_cls  # type: ignore[assignment]
    llm_pkg.AnthropicProvider = fake_cls  # type: ignore[assignment]


def _patch_runtime(provider: t.Any) -> None:
    import sec.runtime.runner as runner_mod

    runner_mod._build_provider = lambda settings, on_call=None: provider  # noqa: ARG005


# ── 提取与执行 ────────────────────────────────────────────────


def _blocks(text: str) -> list[tuple[int, str, str]]:
    """`(行号, 所属 ### 标题, 代码)`。"""
    out: list[tuple[int, str, str]] = []
    heading = ""
    for match in re.finditer(r"```python\n(.*?)```", text, re.S):
        line = text[: match.start()].count("\n") + 1
        context = text[max(0, match.start() - 160) : match.start()]
        for probe in reversed(text[: match.start()].splitlines()):
            if probe.startswith("### "):
                heading = probe
                break
        block = match.group(1)
        if any(token in context for token in NEGATIVE) or SKIP_MARK in block:
            continue
        out.append((line, heading, block))
    return out


class BlockTimeoutError(Exception):
    pass


def _alarm(_signum: int, _frame: t.Any) -> None:
    raise BlockTimeoutError


def run_block(code: str, ns: dict[str, t.Any]) -> None:
    from sec.utils.aio import run_sync

    try:
        compile(code, "<doc>", "exec")
    except SyntaxError:
        body = "\n".join("    " + ln for ln in code.splitlines())
        # 把块内赋值写回模块命名空间：否则同一节后面的块看不到 `goldens` / `agent`
        body += (
            "\n    globals().update({k: v for k, v in locals().items() if not k.startswith('_')})"
        )
        wrapped = "async def __doc__():\n" + body
        exec(compile(wrapped, "<doc>", "exec"), ns)
        run_sync(ns["__doc__"]())
        return
    exec(compile(code, "<doc>", "exec"), ns)


def _check_no_pending(ns: dict[str, t.Any]) -> None:
    from sec.evaluation.runner import PendingReport

    for name in ("report", "r", "run", "filled"):
        value = ns.get(name)
        if isinstance(value, PendingReport):
            raise AssertionError(
                f"`{name} = evaluate(...)` 在异步块里没 await（用户会拿到 coroutine）"
            )


def main(argv: list[str]) -> int:
    targets = argv[1:] or list(DOCS)
    signal.signal(signal.SIGALRM, _alarm)

    failures: list[tuple[str, int, str, str]] = []
    total = 0

    for rel in targets:
        path = NOTES / rel
        if not path.is_file():
            print(f"⚠️  跳过不存在的文档：{rel}")
            continue
        namespaces: dict[str, dict[str, t.Any]] = {}
        blocks = _blocks(path.read_text(encoding="utf-8"))
        print(f"\n{rel}: {len(blocks)} 块")
        for line, heading, code in blocks:
            total += 1
            ns = namespaces.setdefault(heading, build_prelude())
            first = next((ln.strip() for ln in code.splitlines() if ln.strip()), "")
            signal.setitimer(signal.ITIMER_REAL, BLOCK_TIMEOUT_S)
            try:
                run_block(code, ns)
                _check_no_pending(ns)
                print(f"  ✅ L{line}")
            except BlockTimeoutError:
                failures.append((rel, line, first, f"超时（>{BLOCK_TIMEOUT_S}s）"))
                print(f"  ❌ L{line} 超时")
            except Exception as exc:  # noqa: BLE001 — 逐块报告，不中断整轮
                detail = f"{type(exc).__name__}: {exc}"
                failures.append((rel, line, first, detail))
                print(f"  ❌ L{line} {detail[:100]}")
                if "--trace" in argv:
                    traceback.print_exc()
            finally:
                signal.setitimer(signal.ITIMER_REAL, 0)

    print(f"\n通过 {total - len(failures)}/{total}")
    if failures:
        print("\n" + "=" * 70)
        for rel, line, first, detail in failures:
            print(f"\n--- {rel}:{line} ---\n  首行：{first}\n  错误：{detail}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
