---
tags: [rsi, design, proposer]
所属模块: src/sec/rsi/proposer.py
status: 部分实现（default-rsi 已实现，其余 9 个登记为 reserved）
---

# 提案器（proposer）

> ✅ **已实现**：`src/sec/rsi/proposer.py`（`Proposer` 协议 / `ProposerSpec` / `TOOLKITS` / `SingleMutationProposer`）。
>
> 上游：[[rsi/bounds]]（能改哪些字段）、[[harness]]（`AgentDefinition` 与 `FIELD_PATHS`）
> 下游：[[rsi/guard]]（改完留不留）、[[evaluation/report]]（`diff` 与 `Candidate`）

## 自进化

选一个算法，选一个 Benchmark，一个 Agent 就能一轮一轮地优化另一个 Agent。每个候选版本都是一个新版本，改动前先存快照；每个分数都会进入评估中心。

| 工具包 | 算法 |
| --- | --- |
| `default-rsi-toolkit` | 试跑、反思、提升：每轮一个假设、一处改动 |
| `opro-rsi-toolkit` | [OPRO](https://arxiv.org/abs/2309.03409)：从已评分指令的历史中生成新指令 |
| `ape-rsi-toolkit` | [APE](https://arxiv.org/abs/2211.01910)：从示例中归纳候选指令 |
| `ace-rsi-toolkit` | [ACE](https://arxiv.org/abs/2510.04618)：把 Trace 中的经验提炼成 playbook |
| `awm-rsi-toolkit` | [AWM](https://arxiv.org/abs/2409.07429)：从成功的运行中归纳出工作流 |
| `skilladam-rsi-toolkit` | [SkillAdam](https://arxiv.org/abs/2609.08944)：持续更新问题记录，按评分变化调整 Skill 编辑预算 |
| `skillopt-rsi-toolkit` | [SkillOpt](https://arxiv.org/abs/2605.23904)：限制文本编辑幅度，按评分筛选候选，并在训练轮次之间总结经验 |
| `openskill-rsi-toolkit` | [OpenSkill](https://arxiv.org/abs/2606.06741)：先通过外部检索与独立虚拟验证构建技能，再评测冻结的 State |
| `trace-rsi-toolkit` | [TRACE](https://arxiv.org/abs/2608.22793)：对比成功与失败轨迹，进化技能库并测量一致性 |
| `rrsi-rsi-toolkit` | [RRSI](https://arxiv.org/abs/2609.24972)：退火收紧修改预算，测量前先由 Critic 过滤基准过拟合，Pruner 报告不再挣得位置的组件，选择只看噪声下限与 token 成本 |
| `hda-rsi-toolkit` | [HDA](https://arxiv.org/abs/2610.22466)：把增益拆成过拟合、测试时算力、可泛化三段；先做配对显著性检验，不显著就停止归因 |

## HDA 不是提案器，是评估协议

上面最后一个 `hda-rsi-toolkit` 和前 10 个不同类：它**不改任何字段**，规定的是
「一次改动带来的分数变化到底算什么」。所以登记表里它的 `kind="protocol"`、
`target=()`。

它的价值不在「怎么改」，而在「怎么知道自己没在骗自己」——三段分解的公式与
对 sec 的改造建议见 [[rsi/guard]] 的「HDA：增益三段分解」一节。

## 提案器只差三个轴

拆成三个正交量，才能看清 sec 该补什么：

| 轴 | 取值 | 谁负责 |
| --- | --- | --- |
| **提案来源** | 反思 · 历史分数序列 · 样例归纳 · 轨迹提炼 · 外部检索 | **本模块** |
| **变异目标** | `instructions` · `bindings.skills` · `bindings.knowledge` · `bindings.tools` | [[rsi/bounds]]（哪些允许改） |
| **选择规则** | 贪心 · 噪声下限 · 预算退火 · 跨 epoch · 一致性 · 剪枝 | [[rsi/guard]] |

对应到登记表的 `target` 字段：

```python
ProposerSpec(name="ace-rsi-toolkit", target=("bindings.knowledge",), ...)
ProposerSpec(name="skilladam-rsi-toolkit", target=("bindings.skills",), ...)
```

`target` 必须是 `harness.diff.FIELD_PATHS` 的子集——否则提案器会产出一个
`HarnessBounds` 根本看不见的改动。

## sec 的落地状态

| 工具包 | 目标字段 | 状态 | 说明 |
| --- | --- | --- | --- |
| `default-rsi-toolkit` | `instructions` | ✅ `SingleMutationProposer` | 与 `GeneticOptimizer` 同源的变异 |
| `opro-rsi-toolkit` | `instructions` | ⬜ 预留 | 需要 `history`（已评分序列），协议已留参数 |
| `ape-rsi-toolkit` | `instructions` | ⬜ 预留 | 需要标注示例集 |
| `ace-rsi-toolkit` | `bindings.knowledge` | ⬜ 预留 | 需要 trace → playbook 的提炼器 |
| `awm-rsi-toolkit` | `instructions` `bindings.tools` | ⬜ 预留 | 需要「成功轨迹」筛选 |
| `skilladam` / `skillopt` / `openskill` / `trace` | `bindings.skills` | ⬜ 预留 | **前置条件**：见下 |
| `rrsi-rsi-toolkit` | `bindings.skills` `instructions` | ⬜ 预留 | 依赖 [[rsi/guard]] 全部三道闸 |
| `hda-rsi-toolkit` | —（协议） | ⬜ 预留 | 不产生候选；给 [[rsi/guard]] 提供「增益怎么拆」的口径 |

**四个 skill 类工具包的共同前置条件**：`harness/diff.py` 的
`bindings.skills` 现在只记录 `(alias, load_mode)`，**不含 skill 文件内容**。
也就是说改一个 skill 的正文，`HarnessDiff` 报 `empty`、`bounds` 不拦、评估不归因、
`Candidate` 快照也存不到。要上这一类算法，得先把 skill 内容纳入 diff 视野。

## 协议

```python
class Proposer(Protocol):
    async def propose(
        self,
        *,
        current: dict[str, str],      # {字段/提示词名: 文本}
        key: str,                     # 这一轮只改这一处
        feedback: str = "",           # 「为什么不够好」
        history: Sequence[PromptCandidate] = (),   # OPRO 会用
    ) -> dict[str, str] | None: ...
```

两条约定：

1. **一次只改一处**（`key`）——否则「分数涨了归功于谁」无从判断。
2. **返回 `None` 表示这轮不出候选**，而不是返回原文。原文等价于「没改」，
   混进候选列表会污染 `history`。

## 相关

- [[rsi/bounds]]（能改哪些字段、三个阶段门）
- [[rsi/guard]]（噪声下限 / 泄漏闸 / 一致性）
- [[rsi/RSI总览]]（本包 MOC）
- [[ragas借鉴规划]]（③ 指标 prompt 的优化器，是本模块的近亲）
- [[evaluation/report]]（`Candidate` / `ReportDiff` 的采纳口径）
- [[harness]]（`AgentDefinition` / `FIELD_PATHS`）
