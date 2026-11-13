# 第 15 课：评估 —— 怎么知道 Agent「变差了」

> 📁 代码：`tutorial/15-evaluation.py`
> ⏱ 30 分钟
> 前提：`uv sync`（**不需要 API key**，全程用假 provider）
>
> 跑法：
> ```bash
> uv run python tutorial/15-evaluation.py
> ```

## 🎯 目标

前面 14 课都在教「怎么让 Agent 工作」。这一课解决：

> **改了 prompt / 换了模型 / 加了工具之后，怎么知道它变好了还是变差了？**

靠「感觉」不行——同一个问题问三次，得三个不同答案，你没法判断
「这次答得差」是模型的问题还是运气。

**评估 = 一批固定的 case + 一套可重复的指标 + 一个能对比的报告。**

跑完这一课你能：

| 能力 | 你会用 |
| --- | --- |
| 秒级回归（改 prompt 后立刻知道有没有变差） | `Dataset` + 4 个离线指标 + `evaluate()` |
| 测「好不好」而不是「像不像」 | `GEval` / `Faithfulness` |
| 一次没过，自己纠正一次 | `Remedy` + `max_attempts` |
| 判断新版本能不能采纳 | `diff()` + `HarnessBounds` |

---

## 📝 代码

四段，按「越往下越贵」的顺序：

```python
# ① 离线回归（不调 LLM，零成本）
report = await evaluate(
    build_dataset(),
    [ExactMatch(), ToolCall(), Contains(fragments=("结论",))],
    settings=SETTINGS,
    agent=build_agent(),
    provider=FakeClassifier({"high": "高风险", "low": "中风险"}),   # ← low 故意答错
)
print(report.render())

# ② LLM 指标（要 judge，花钱）
result = await GEval(provider=judge, criteria="结论明确、有理由", threshold=0.7).measure(run)

# ③ 自愈（要重跑，花钱）
healed = await run_case(
    case, ..., metrics=[ExactMatch()], remedies=[RetryWithHint()], max_attempts=2
)

# ④ 两版对比 + 边界（纯计算）
diff(baseline, improved).accepted            # True/False
check_diff(["instructions", "policy.memory"], bounds=HarnessBounds(stage=2))
```

实跑输出（节选）：

```text
① 离线回归
dataset: risk-smoke   passed 2/3   tokens 0   0.0s

metric          mean     min  fail
contains        1.00    1.00     0
exact_match     0.67    0.00     1
tool_call       1.00    1.00     0

失败明细:
  c2  exact_match=期望 '结论：低风险'，实际 '结论：中风险'

③ 自愈
不开自愈: output='结论：中风险'  provider 调用 2 次
开自愈:   output='结论：高风险'  provider 调用 3 次（多花了 1 次调用换一个正确答案）

④ 边界
只改 prompt              ✅      mutable only: ['instructions']
改 prompt + 放松记忆       ❌      attribution ambiguous: pinned ['policy.memory'] mixed with mutable
改护栏                    ❌      meta boundary touched
```

---

## 🔍 逐行讲

### 代码 1：`Case` 和 `CaseRun` 必须分开

```python
@dataclass(frozen=True, slots=True)
class Case:                       # 静态期望：人写的，能进 git
    id: str
    task: str
    expected: str | None = None
    expected_tools: tuple[str, ...] = ()

@dataclass(frozen=True, slots=True)
class CaseRun:                    # 动态结果：跑出来的，每次不同
    case: Case
    output: str = ""
    tool_calls: tuple[str, ...] = ()
    retrieval_context: tuple[str, ...] = ()
    error: str | None = None
```

**为什么不合成一个**（DeepEval 的 `LLMTestCase` 是合的）：
你没法在共享数据集里放「上次跑的结果」，也没法比较两次运行。

### 代码 2：离线指标的价值是「便宜到可以每次都跑」

| 指标 | 判定 | 成本 |
| --- | --- | --- |
| `ExactMatch` | 输出 == 期望（归一化空白/大小写） | 0 |
| `Contains` | 包含全部关键片段（支持部分得分） | 0 |
| `Regex` | 匹配正则 | 0 |
| `ToolCall` | 工具集合 == 期望（`exact` / `subset`） | 0 |

这四个指标**不调 LLM**，所以：
- 改一行 prompt → 跑一遍 → **1 秒出结果**
- 能进 CI（不烧钱）
- 结果**完全确定**（同一输入永远同一分数）

> 90% 的回归问题（格式错了、字段漏了、工具没调）这四个就够了。

### 代码 3：`passed` 是「所有指标都过」

```python
@dataclass(frozen=True, slots=True)
class CaseEvaluation:
    @property
    def passed(self) -> bool:
        if self.error is not None:
            return False
        return all(m.passed for m in self.metrics)   # ← all，不是 mean
```

**为什么不用「均分过」**：门禁语义。`exact_match=1.0` + `faithfulness=0.3`
均分 0.65 看着能过，但忠实度已经崩了。

报告给两套口径：

| 看什么 | 回答 |
| --- | --- |
| `passed / total` | 「这批还有多少没过」——回归门禁 |
| `score_by_metric` | 「哪个维度退化了」——调优 |

### 代码 4：LLM 指标失败不抛异常

```python
try:
    text = await _ask(self.provider, prompt)
except Exception as exc:
    return MetricResult(score=0.0, reason=f"judge 调用失败: {exc}")
```

**为什么**：抛异常会让整个 case 的评估中断，其他指标拿不到结果。
返回 0 分 + reason，报告里能看出「是 judge 挂了还是真答错了」。

**`Faithfulness` 的特例**：没有检索上下文时返回 `1.0` 且**不调 LLM**——
这是「不适用」不是「失败」，白花钱调 judge 是浪费。

### 代码 5：自愈只影响这一次 run

```python
healed = await run_case(
    case, ..., metrics=[ExactMatch()], remedies=[RetryWithHint()], max_attempts=2
)
```

流程：

```text
跑 → 打分 → 没过 → Remedy.propose() → 拿到一条纠正
   → 纠正作为**新 turn** 续跑同一个 session → 再打分
```

**两个关键约束**：

1. **不改 `Agent.instructions`**：否则偶发问题会变成永久规则，下次评估的
   baseline 也变了。
2. **默认 `max_attempts=1`（关闭）**：自愈 = 额外 LLM 调用 = 悄悄变贵。
   实测对比：不开自愈 2 次调用答错，开自愈 3 次调用答对——**多花的钱必须显式授权**。

> 踩过的坑：最初用 `user_messages` 注入纠正，实测 provider 被调 **3 次**。
> 因为 `user_messages` 是 **steering**（当前 turn 内插话），会让模型把已经答错的
> 内容再答一遍。改成「作为新 turn 的输入」才对。

### 代码 6：`diff` 的判据是「任一退化就拒绝」

```python
@property
def accepted(self) -> bool:
    return bool(self.improved) and not self.regressed
```

**为什么不是「均分提升」**：通过率 +5% 但 `faithfulness` -40%，不能算变好。
RSI 最怕「为了指标好看而牺牲别的维度」。

### 代码 7：实验边界 —— 哪些字段**不许**自动改

```python
bounds = HarnessBounds(stage=2)
check_diff(["instructions"], bounds=bounds)                      # ✅ 可采纳
check_diff(["policy.memory"], bounds=bounds)                     # ❌
check_diff(["instructions", "policy.memory"], bounds=bounds)     # ❌ 归因不清
check_diff(["guardrails"], meta_touched=True)                    # ❌ 元边界
```

四态判定：

| 改动 | 结论 | 理由 |
| --- | --- | --- |
| 只有 mutable | ✅ 采纳 | 正常候选 |
| 只有 pinned | ❌ 拒绝 | 不是优化目标 |
| mutable + pinned 混改 | ❌ 拒绝 | **归因不清** |
| 碰到元边界 | ❌ 拒绝 | 改考卷 / 关护栏 |

**核心**：`pinned` 字段**也参与 diff**，但结论是「拒绝」而不是「忽略」。
否则「B 版同时改了 prompt 和 temperature，指标涨了」时你没法判断功劳归谁。

`stage` 控制放开多少：

| stage | 可改 |
| --- | --- |
| 1 | prompt / 工具描述 / 技能 / 交接拓扑 |
| 2 | + 预算（`max_steps`）、知识库 |
| 3 | + temperature / embedding |

---

## ✋ 练习

### 练习 1：让一个 case 跑挂（3 分钟）

在 `build_dataset()` 里加一条，然后让 provider 抛错：

```python
Case(id="c4", task="risk boom", expected="结论：高风险")
```

**观察**：`render()` 的失败明细里显示 `c4  <run>=RuntimeError: ...`，
`metric` 列是 `<run>` 而不是指标名——区分「跑挂了」和「分数低」。

### 练习 2：把阈值调高（3 分钟）

```python
ExactMatch(threshold=1.0)   # 默认就是 1.0
Contains(fragments=("结论", "风险"), threshold=0.9)
```

**观察**：`Contains` 支持部分得分（`score = 命中数 / 总数`），
`threshold` 决定「多少分算过」。`mean` 和 `fail` 两列会不同。

### 练习 3：加一个 LLM 指标（5 分钟）

```python
from sec.evaluation import Faithfulness

# 给 case 加 context（goldens），否则 Faithfulness 返回 1.0 不适用
Case(id="c1", ..., context=("高风险需要人工复核",))
result = await Faithfulness(provider=judge, threshold=0.8).measure(run)
```

**观察**：`judge` 返回 `{"supported": 2, "total": 3}` 时 score = 0.67。

### 练习 4：看 `stage` 怎么拦（3 分钟）

```python
for stage in (1, 2, 3):
    b = HarnessBounds(stage=stage)
    print(stage, b.allows("runtime.max_steps"), b.allows("instructions"))
```

**观察**：`instructions` 三个阶段都是 `True`，`max_steps` 只有 stage ≥ 2 才 `True`。
**为什么**：抬高 `max_steps` 是「多花钱买通过率」，没有成本指标守门之前不许放开。

### 练习 5：把整批评估跑成 CI 门禁（5 分钟）

```python
report = await evaluate(dataset, [ExactMatch(), ToolCall()], ...)
assert report.pass_rate >= 0.9, f"回归：{report.failures}"
```

这就是 CI 里「改 prompt 的 PR 必须通过」的写法——只跑离线指标，**零成本、秒级**。

---

## ⚠️ 常见坑

### 坑 1：`expected=None` 时 `ExactMatch` 恒过

```python
Case(id="c1", task="随便说点什么")             # expected 是 None
await ExactMatch().measure(run)                 # score=1.0
```

**这是有意的**：`expected=None` 表示「只检查行为约束」（比如 `ToolCall`），
不是「期望输出是空字符串」。但如果你忘了写 `expected`，会得到一个假的通过。

**检查方法**：`report.score_by_metric["exact_match"] == 1.0` 且 case 数是 0 时才可疑。

### 坑 2：以为 `evaluate()` 会给每个 case 同一个 session

**不会**。默认每个 case 独立 `store`（`in_memory`），互不污染。

如果共享，第二个 case 会看到第一个的历史——评估结果就不可重复了。

### 坑 3：自愈开着却以为「不花钱」

```python
run_case(..., max_attempts=3)   # 最坏情况 = 4 次完整 run
```

`max_attempts` 是**硬上限**，不是「尝试到成功为止」。默认 1 = 关闭。

### 坑 4：把扰动放进 `mutable`

```python
# ❌ 错：让 RSI 有机会改扰动配置
HarnessBounds(mutable={"eval_config.perturbation": "none"})
```

打乱选项后**绝对分数会下降**（靠位置猜对的现在猜不对了）。
如果扰动进 `mutable`，最优策略就是**关掉打乱**来提分。

扰动属于 `EvalConfig`（人定、一次评估内锁定），**RSI 不可改**。

### 坑 5：以为 `diff` 只看分数

`diff()` 只看**报告层**。真正判断「能不能采纳」要 `check_diff()`：

```python
diff(baseline, candidate).accepted            # 指标有没有退化
check_diff(changed_fields, bounds=bounds)     # 改动在不在允许范围
```

**两个都要过**：指标没退化但改了 `guardrails` → 仍然拒绝（元边界）。

---

## 📌 小结

1. **`Case`（人写）和 `CaseRun`（跑出来）分开**——否则数据集里会混进历史结果。
2. **离线指标先跑**：4 个不调 LLM 的指标，秒级、零成本、能进 CI，覆盖 90% 回归。
3. **`passed` 是「全过」不是「均分过」**——门禁语义，任何维度退化都要拦。
4. **自愈默认关闭**，开了最多 `max_attempts` 次，纠正作为新 turn 注入。
5. **能采纳 = 指标没退化 + 改动可归因**，`pinned` 字段参与 diff 但结论是拒绝。
6. **`guardrails` / 指标阈值 / 数据集永久不可配**——放开它们等于让被测对象改考卷。

---

## 🔗 下一步

| 想做的事 | 看哪里 |
| --- | --- |
| 搞懂「哪些字段能自动改」 | [[evaluation/bounds]] |
| 用真实模型跑（要 API key） | 把 `provider=` 去掉，用 `Settings.from_env()` |
| 把 Agent 作为可版本化目录管理 | [[evaluation/harness]] + 教程待补 |
| 完整指标清单 | [[evaluation/metric]] · [[evaluation/judges]] |
