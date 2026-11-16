---
tags: [evaluation, design, remedy]
所属模块: src/sec/evaluation/remedy.py
status: implemented; RetryWithHint / ReRetrieve / Escalate
---

# 自愈（remedy）

> 归属：`src/sec/evaluation/remedy.py`（已实现）
> 上游：[[evaluation/diagnosis]]（拿到「哪里坏了 + 怎么修」）
> 接入点：`runner.run_sample(max_attempts=...)`（续跑同 session）

## 职责

运行时评估不合格 → **在同一次 run 内**注入纠正指令 → 让 Agent 重答。

```python
# 用法（P2）
result = await run(
    settings, registry, system_prompt, task,
    self_heal=SelfHeal(
        metrics=(Faithfulness(threshold=0.8),),
        remedy=RetryWithHint(max_attempts=1),
    ),
)
```

## 接入点：`user_messages` steering（已经现成）

`run_loop` 里已有一条机制：

```python
# runtime/loop.py（已存在，不是新增）
steering = await _drain(user_messages)
if steering is not None:
    await _append_and_persist(session, store, Message.user(steering))
    continue          # ← 注入一条 user 消息，模型接着跑
```

**自愈 = 往 `user_messages` 里塞一条纠正消息**。

```python
async def user_messages():
    while True:
        yield await hint_queue.get()
```

**这也顺带解释了为什么不需要新概念**：自愈复用的是「用户在对话中途插话」的同一条路径。
模型视角完全一样——「用户说上一轮不对，让我改」。

## 触发时机

| 方案 | 时机 | 成本 | 问题 |
| --- | --- | --- | --- |
| A. 每个 `turn_end`（`stop_reason="stop"`） | 每次 assistant 收尾 | 🔴 每 run 多 N 次 judge 调用 | 中间轮次也要评，浪费 |
| **B. `agent_before_settle`** | run 收尾前一次 | 🟡 每 run +1 次 | 需要 loop 支持「回去再跑一轮」 |
| C. 调用方显式标记「这是交付物」 | 最省 | 🟢 | 要求 Agent 自己声明 |

**选 B**，但要说清改动：

```
run_loop 现在：turn 循环结束 → 返回 LoopResult
需要改成：turn 循环结束 → dispatch(agent_before_settle) → 若有 steering 则**回到 turn 循环**
```

`agent_before_settle` 已经是 actionable 事件，但目前只在 `runner` 里 `dispatch` 一次（不消费返回）。
P2 要让它能返回「继续跑一轮」的信号。

**替代方案（零改 loop）**：run 结束后**续跑一次**

```python
result = await agent.run(task, settings=s, store=store)
if not healed(result):
    result = await agent.run(hint, settings=s, store=store, session_id=result.session_id)
```

**代价**：多一次 run 生命周期（`agent_start` / `agent_end` / session 状态翻转）。
**收益**：零改动，先能跑。

**分期**：P2 先做「续跑版」（零改动），P3 做「run 内版」（改 loop）。

## `Remedy` 协议

```python
class Remedy(Protocol):
    def propose(self, run: SampleRun, evaluation: CaseEvaluation) -> Correction | None:
        """返回「要注入的纠正」；返回 None = 不自愈。"""
```

入参从 `(case, run, evaluation)` 简化为 `(run, evaluation)`——静态期望与动态产物
已合并进 `SampleRun.sample`。

**为什么返回 `str | None` 而不是直接塞队列**：Remedy 是**纯策略**（可测试、可替换），
注入由 `SelfHeal` 驱动。

### 三个内置

#### `RetryWithHint(max_attempts=1)`

```python
hint = f"上一轮回答有问题：{result.reason}\n请按这个要求重答：{result.diagnosis.suggestion}"
```

| 参数 | 说明 |
| --- | --- |
| `max_attempts` | **硬上限**，默认 1。评估→重试→又不过，会无限烧钱 |

**只注入 `suggestion`，不注入完整证据**：证据已经在上下文里（检索结果没被清掉），
重复塞会浪费 token。

#### `ReRetrieve()`（P3）

```python
# 用 diagnosis.evidence 重新检索，把新证据作为 user 消息注入
hint = f"补充资料：\n{new_evidence}\n请基于这些重新回答。"
```

**需要 `cognition`**：`SelfHeal` 得能访问它。

#### `Escalate()`

```python
# 放弃自动修复：返回 None（不自愈），并把 reason 记进 RunResult
```

**什么时候用**：`category="forbidden_tool"`（模型越权了）——重试可能再越权一次，
该走审批（[[guardrails/api]] 的 `approval_pending`）。

### category → Remedy 的默认映射

`SelfHeal` 内置一张表（可覆盖）：

| category | 默认动作 |
| --- | --- |
| `unsupported_claim` / `missing_fact` / `off_topic` / `output_mismatch` / `format_mismatch` / `low_quality` | `RetryWithHint` |
| `retrieval_miss` / `retrieval_noise` / `retrieval_ranking` | `ReRetrieve` |
| 未知 category | `Escalate`（保守：不瞎给提示） |

## 关键决策

### 决策 1：只影响**这一次 run**，不改 Agent 配置

| 做法 | 后果 |
| --- | --- |
| 自愈时改 `Agent.instructions` | 下次 run 也带了纠正 → 模型可能把上次的偶发问题记成永久规则 |
| **只注入一条 user 消息** | 历史里留下「用户纠正过」，但 Agent 定义不变 |

**要「永久改进」的是 [[evaluation/评估总览]] 的 RSI 路径**（离线、有人审核），不是自愈。

### 决策 2：硬上限 `max_attempts`，默认 1

```python
# ❌ 无限循环的写法
while not passed:
    hint = await remedy.propose(...)
```

**默认 1 次**：一次自愈能解决的（格式、漏调工具）第二次就好了；解决不了的（知识缺失）
再试也是烧钱。

**为什么不做「分数提升就继续」**：判断「提升」本身要一次 judge 调用，且抖动会让它一直「像在提升」。

### 决策 3：自愈失败要**留痕**，不能静默

```python
RunResult(
    ...,
    healing_attempts=2,
    healing_history=(HealingAttempt(reason="...", hint="...", score_after=0.4),),
)
```

**为什么**：评估发现「自愈经常无效」是重要信号——说明问题不在「模型没听指令」，
而在检索/工具/知识。没有留痕就永远发现不了。

### 决策 4：`SelfHeal` 是**可选参数**，默认关闭

```python
result = await agent.run(task, settings=s)                        # 不自愈
result = await agent.run(task, settings=s, self_heal=SelfHeal(...))  # 开
```

**默认关**：自愈 = 额外 LLM 调用 = 额外延迟和成本。生产默认开是「悄悄变贵」。

## 与护栏的分工（容易混）

| | 护栏（[[guardrails/api]]） | 自愈（本篇） |
| --- | --- | --- |
| 判据 | 规则 / LLM 校验器（**同步、快**） | 评估指标（**可能慢**） |
| 动作 | `Block`（拦住） / 挂起审批 | **注入纠正后重试** |
| 何时 | 输入 / 输出 / 工具调用前后 | run 收尾前（或续跑） |
| 默认 | 可开可关 | **关** |

**一句话**：护栏说「不许这样」，自愈说「再试一次，这样改」。

**两者可以叠加**：护栏拦住危险输出；自愈修「质量不够」的输出。

## 改动面

| 文件 | 改动 | 期 |
| --- | --- | --- |
| `evaluation/remedy.py` | 新增（`Remedy` 协议 + 3 内置 + category 映射） | P2 |
| `runtime/runner.py` | `run(self_heal=)` 参数；「续跑版」实现 | P2 |
| `runtime/runner.py` | `RunResult.healing_attempts` / `healing_history` | P2 |
| `runtime/loop.py` | `agent_before_settle` 支持「继续跑一轮」（run 内版） | P3 |

## 未实现

| 能力 | 状态 |
| --- | --- |
| `Remedy` 协议 + `RetryWithHint` + `Escalate` | ⏸ P2 |
| 续跑版自愈（零改 loop） | ⏸ P2 |
| run 内自愈（`agent_before_settle` 回环） | ⏸ P3 |
| `ReRetrieve` | ✅ 已实现（提示层；改检索参数仍属 P3） |
| 自愈的多臂探索（试两种 hint 选好的） | ❌ 决定不做——那是 RSI 的事，成本高 |
| 自愈成功率的自动统计 | ⏸ P3（`healing_history` 有了就能算） |

## 对应实现

> `src/sec/evaluation/remedy.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 31 | `class Correction` | 一次纠正的具体做法：往会话里追加一条 user 消息，然后重跑。 |
| 39 | `class Remedy` | 从「失败的一次评估」推导「下一次该怎么说」。 |
| 53 | `class RetryWithHint` | 把 `Diagnosis.suggestion` 塞回 prompt —— 最便宜、最常用的一招。 |
| 77 | `class Escalate` | 不做任务级纠正，只让模型「重读要求再答一次」。 |
| 95 | `class ReRetrieve` | 针对「检索没拿到依据」的诊断：要求模型先检索再回答。 |

## 相关

- [[evaluation/diagnosis]]（`suggestion` 从哪来）
- [[evaluation/metric]]（`MetricResult`）
- [[runtime/loop]]（`user_messages` steering）
- [[runtime/runner]]（`RunResult` / `self_heal`）
- [[guardrails/api]]（与自愈的分工）
- [[evaluation/评估总览]]（MOC）
