---
tags: [apps, server, design, feedback, rsi]
所属模块: —（规划中，代码未建）
status: planned
---

# 用户反馈（点赞 / 点踩）

> **⏸ 规划中。目前 SDK 和 server 都不支持。**
>
> 这是 **RSI 闭环的起点**：真实使用中的差评，比人工写的 case 更有价值。

## 职责

记录「用户对某条 assistant 输出的评价」，并提供两条消费路径：

```text
用户点踩
   ↓
feedback 表（server 自建）
   ↓
① 聚合看板：这个 agent 的差评率 / 常见原因
② 导出成 Dataset → sec.evaluation.evaluate()（RSI 的数据源）
```

## 数据模型

```sql
CREATE TABLE feedback (
    id          TEXT PRIMARY KEY,
    session_id  TEXT NOT NULL,
    entry_id    TEXT NOT NULL,          -- 被评价的 assistant 消息（SessionEntry.id）
    user_id     TEXT NOT NULL,
    rating      TEXT NOT NULL,          -- 'up' | 'down'
    reason      TEXT,                   -- 可选：'wrong_fact' | 'off_topic' | 'too_verbose' | 'tool_misuse' | 'other'
    comment     TEXT,                   -- 可选：用户自由文本
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
-- 一个人对一条消息只有一次评价（改主意 = UPDATE）
CREATE UNIQUE INDEX ux_feedback_entry ON feedback(entry_id, user_id);
CREATE INDEX ix_feedback_session ON feedback(session_id, created_at DESC);
CREATE INDEX ix_feedback_agent ON feedback(user_id, rating, created_at DESC);
```

**为什么独立表，不用 `Message.metadata`**：

| 方案 | 问题 |
| --- | --- |
| 写进 `Message.metadata["sec.feedback"]` | 在 `MessageRow.content` 的 JSON 里，**查不了**「上个月所有差评」；聚合要全表扫 JSON |
| **独立 `feedback` 表** | 可索引、可聚合、可 join；且反馈生命周期与消息分离（消息删了反馈可以留作统计） |

**两条都写**（可选增强）：`feedback` 表是真值；同时把 `{"rated": "down"}` 写进
`Message.metadata` 只用于**前端渲染**（刷新时不用额外查）——但**绝不进模型上下文**。

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `PUT` | `/sessions/{sid}/messages/{eid}/feedback` | 点赞/点踩（幂等，重复调用 = 改主意） |
| `DELETE` | `/sessions/{sid}/messages/{eid}/feedback` | 取消评价 |
| `GET` | `/sessions/{sid}/feedback` | 该会话的全部评价（前端渲染用） |
| `GET` | `/feedback/stats?agent_id=&since=` | 聚合：总数 / 好评率 / reason 分布 |
| `POST` | `/feedback/export` | ⭐ 导出成 `Dataset`（见下） |

`PUT` 的 body：

```json
{
  "rating": "down",
  "reason": "wrong_fact",       // 可选
  "comment": "金额算错了"        // 可选
}
```

`reason` 是**枚举**（不是自由文本）：自由文本没法聚合，但它放在 `comment` 里保留。
枚举值直接对齐 SDK 的 `Diagnosis.category`，这样「用户说的」和「指标诊断的」能对照：

| `reason` | 对应 `Diagnosis.category` |
| --- | --- |
| `wrong_fact` | `unsupported_claim` / `output_mismatch` |
| `off_topic` | `off_topic` |
| `too_verbose` | `low_quality` |
| `tool_misuse` | `tool_misuse` |
| `other` | — |

## 导出成 Dataset（RSI 的关键一步）

```http
POST /feedback/export
{"agent_id": "code-reviewer", "since": 1730000000, "min_rating": "down"}

200 OK
{"dataset": {"name": "feedback-2026-11", "cases": [
  {"id": "c1", "task": "审查 paths.py 的路径穿越防护", "expected": null,
   "metadata": {"feedback": "down", "reason": "wrong_fact", "source_session": "..."}}
]}}
```

**为什么 `expected` 是 `null`**：用户只说了「不好」，没说「应该是什么」。所以导出的
**不是**「标准答案用例」，而是「**已知会失败**的输入」。

用途：

| 用法 | 做法 |
| --- | --- |
| 回归门禁 | 这些 case 当前的分数应该低；改 prompt 后应该上升 |
| 自愈 | 用 `Remedy` 对这些 case 生成纠正，人工审核后进 `ExecutionRules` |
| 诊断 | 对差评 case 跑 `Faithfulness` / `GEval`，看是不是和用户说的一致 |

**不导出 `rating=up`**：好评没有改进价值（但保留在 DB 里做统计）。

## 关键决策

### 决策 1：反馈**不进模型上下文**

| 方案 | 问题 |
| --- | --- |
| 把「这条被踩过」写进下一轮的 prompt | 模型会「道歉式改口」，污染后续对话 |
| **只在 UI 展示 + 后台统计** | 模型不知道自己被评价，行为稳定 |

**例外**：如果用户主动说「上次你答错了」——那是用户的话，不是系统注入。

### 决策 2：评价幂等，不做「历史记录」

一个人对一条消息只有**当前**评价（`UNIQUE(entry_id, user_id)`）。改主意 = `UPDATE`。

**不做**「评价历史」（`feedback_log` 表）：统计只需要当前态度；要追溯可以在
`comment` 里写。

### 决策 3：不做「多用户投票」

| 方案 | 问题 |
| --- | --- |
| 一条消息 N 个用户的投票，按多数算 | 一个恶意用户能反复踩；且「多数」对 3 人团队没意义 |
| **每条消息每个用户独立一条** | 统计时按 `user_id` 分组，要「团队共识」自己算 |

### 决策 4：`reason` 用枚举，自由文本放 `comment`

枚举能聚合（「60% 的差评是 `wrong_fact`」→ 去改检索）；自由文本只能人看。

**两个都留**：枚举给机器，`comment` 给人。

## 分期

| 期 | 内容 |
| --- | --- |
| **P0.5** | `feedback` 表 + `PUT/DELETE/GET` + chat 页的点赞点踩按钮 |
| **P1** | `/feedback/stats` 聚合 |
| **P3** | `/feedback/export`（依赖 `evaluation` 已实现 ✅） |

**P0.5 就做**：它和 chat 页是同一批工作，晚做就要回头改 `MessageList` 组件。

## 相关

- [[SecGoferServer/api]]（路由总表）
- [[SecGoferWeb/chat]]（前端按钮）
- [[evaluation/评估总览]]（导出的消费方）
- [[evaluation/dataset]]（`Case` 结构）
- [[evaluation/diagnosis]]（`reason` 枚举对齐 `Diagnosis.category`）
