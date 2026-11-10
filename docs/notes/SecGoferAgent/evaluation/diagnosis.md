---
tags: [evaluation, design, diagnosis]
所属模块: src/sec/evaluation/metric.py
status: implemented
---

# 诊断（diagnosis）

> 归属：`MetricResult.diagnosis`（见 [[evaluation/metric]]）
> 消费方：[[evaluation/remedy]]（自愈）、[[evaluation/report]]（失败明细）

## 职责

把「分数低」变成「**哪里坏了 + 怎么修**」。

```python
@dataclass(frozen=True, slots=True)
class Diagnosis:
    category: str                   # 机器可判的类别
    evidence: tuple[str, ...] = ()  # 支撑判断的片段
    suggestion: str = ""            # 可执行的修复建议
```

**三段的用途完全不同**：

| 字段 | 谁消费 | 例子 |
| --- | --- | --- |
| `category` | **程序**（决定用哪个 Remedy） | `"unsupported_claim"` |
| `evidence` | 人 / 报告 | `("合同有效期 3 年",)` |
| `suggestion` | **模型**（塞回 prompt） | `"只使用证据里出现的条款，不要推断期限"` |

## 为什么要它（`reason: str` 不够）

`reason` 是给人看的自由文本：

```python
MetricResult(score=0.3, reason="回答里有 2 个说法找不到依据")
```

程序拿它**没法决策**——要么正则匹配关键词（脆弱），要么再调一次 LLM 判断「该重试还是该放弃」（贵）。

`Diagnosis` 把「判断」和「解释」分开：

```python
MetricResult(
    score=0.3,
    reason="回答里有 2 个说法找不到依据",
    diagnosis=Diagnosis(
        category="unsupported_claim",                    # ← 程序读这个
        evidence=("合同有效期 3 年", "违约金为 30%"),      # ← 报告读这个
        suggestion="只使用证据里出现的条款，不要推断期限",   # ← 模型读这个
    ),
)
```

## 内置指标的 category 标准值

| 指标 | category | evidence 含义 | suggestion 方向 |
| --- | --- | --- | --- |
| `Faithfulness` | `unsupported_claim` | 无证据支撑的 claim 列表 | 「只用证据里的内容」 |
| `Faithfulness` | `no_context` | 空 | 「没有任何上下文可用于核对」 |
| `ToolCall` | `missing_tool` | 期望却未调用的工具 | 「先调用 X 获取证据」 |
| `ToolCall` | `forbidden_tool` | 出现的不该调用的工具 | 「不要使用 X」 |
| `ToolCall` | `extra_tool` | `allow_extra=False` 时多调的工具 | 「只调用 Y」 |
| `Contains` | `missing_fragment` | 缺失的片段 | 「回答需包含 X」 |
| `AnswerRelevancy` | `off_topic` | 反推出的问题（说明跑题到哪） | 「直接回答用户问的 X」 |
| `ContextRecall` | `missing_ground_truth` | 未出现在 context 的 claim | 「扩大检索范围」 |
| `GEval` | `low_score` | 失败的 evaluation_steps | 模型给的改进建议 |

**自定义指标随便加**——没有 Enum，`category` 只是 `str`。

## 关键决策

### 决策 1：`category` 用**开放字符串**，不用 Enum

| 方案 | 问题 |
| --- | --- |
| `Enum` / `Literal` 封闭集合 | 用户写自定义指标时**必须改 SDK** 才能加新类别 |
| **开放 `str` + 内置约定** | 内置指标用文档里的标准值；自定义指标用 `"myapp.custom_thing"` 风格 |

**代价**：拼错 `category` 不会报错。缓解——`Remedy` 对未知 category 一律走「保守策略」
（`RetryWithHint` 而不是 `Escalate`）。

### 决策 2：`evidence` 存**片段原文**，不存 id

```python
# ✅ 报告里能直接看懂
Diagnosis(category="unsupported_claim", evidence=("合同有效期 3 年",))

# ❌ 还要再查一次才知道是什么
Diagnosis(category="unsupported_claim", evidence=("01a1be94...",))
```

**代价**：内存占用（评估是离线批处理，可接受）。
**约束**：每条截断（比如 120 字），避免报告爆炸。

### 决策 3：`suggestion` 面向**模型**，不是面向人

```python
# ❌ 人话：「这个答案不够忠实」
# ✅ 模型话：「只使用证据里出现的条款，不要推断期限」
```

**理由**：`suggestion` 会被 [[evaluation/remedy]] 直接塞回对话当纠正指令。
写成「人话点评」模型不知道该怎么改。

### 决策 4：没有 `diagnosis` 时不要伪造

```python
# 规则式指标（ExactMatch）通常没能力诊断「为什么错」
MetricResult(score=0.0, reason="期望「中风险」，实际「低风险」", diagnosis=None)
```

`diagnosis=None` 的语义是「**这个指标不知道该怎么修**」——`Remedy` 遇到它就不自愈
（避免「瞎猜式重试」）。

## 一个完整例子

```python
# Faithfulness 产出
Diagnosis(
    category="unsupported_claim",
    evidence=("合同有效期为三年",),
    suggestion="回答里的期限必须能在检索到的文档中找到原文，不要从常识推断",
)

# 报告里显示（纯文本，不是代码）
# c3  faithfulness=0.50  2 个说法无依据：合同有效期为三年
#     建议: 回答里的期限必须能在检索到的文档中找到原文

# 自愈时塞进对话
Message.user("上一轮回答有问题：合同有效期为三年 找不到依据。"
             "回答里的期限必须能在检索到的文档中找到原文，不要从常识推断。")
```

## 未实现

| 能力 | 状态 |
| --- | --- |
| `Diagnosis` 结构 + 内置指标的 category | ✅ 已实现（`metric.py` + `judges.py`） |
| 诊断的**自动归类**（把任意 reason 归类成 category，给自定义指标用） | ❌ 决定不做——需要 LLM，且自定义指标自己最懂怎么归类 |
| 诊断置信度（`diagnosis.confidence`） | ❌ 过度设计：分数本身就是置信度信号 |

## 对应实现

> `src/sec/evaluation/metric.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 35 | `class Diagnosis` | 「为什么没通过」的机读版本 —— 三段各有一个消费者。 |
| 51 | `class MetricResult` | 一个指标在一个用例上的判定。 |
| 70 | `class Metric` | 指标协议：结构化满足即可，不必继承。 |
| 85 | `class ExactMatch` | 输出 == 期望（可选归一化空白与大小写）。 |
| 117 | `class Contains` | 输出包含**全部**关键片段。 |
| 151 | `class Regex` | 输出匹配正则（`search`，不要求整串匹配）。 |
| 173 | `class ToolCall` | 工具调用集合是否符合期望。 |

## 相关

- [[evaluation/metric]]（`MetricResult` 的宿主）
- [[evaluation/remedy]]（消费 `category` + `suggestion`）
- [[evaluation/report]]（渲染 `evidence`）
- [[evaluation/评估总览]]（MOC）
