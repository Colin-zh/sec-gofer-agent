---
tags: [sdk, design, harness, agents]
所属模块: src/sec/harness
status: planned
---

# builtin agent 目录（SDK 内置）

> **⏸ 规划中。** 定义 SDK 内置 agent（`src/sec/harness/`）的完整目录：每个 agent 是谁、
> 演示哪个技术点、之间怎么连。现状只有 `code-reviewer` / `fixer` 两个，其余待建。
> 目录格式见 [[evaluation/harness]]，供给模型见 [[SecGoferServer/agents]]。

## 目的

builtin agent 有两个使命：

1. **开箱即用**：server 空目录回退（[[SecGoferServer/agents]] 决策 1），用户不定义任何
   agent 也能干活。
2. **能力范本**：把 SDK 支持的每个技术点（as_tool / handoff / skill / tool / 权限 / 记忆 /
   审批 / 并行）至少有一个 agent 演示，作为用户写自己 harness 的参照。
   **例外**：mcp 是**宿主**能力，不进 builtin（接线示例在 `docs/tutorials/tutorial/demos/12_custom_tool.py`）；
   custom tool 用 `local:`（agent 本地工具）在 builtin 里演示（data-analyst 的 `calc`）。

## 能力清单

| # | 能力 | 形态 | 说明 |
| --- | --- | --- | --- |
| 1 | as_tool 委派 | 运行时 | orchestrator 调子 agent 回收结果（[[orchestration/subagent]]） |
| 2 | handoff 交接 | 运行时 | 控制权转移（[[runtime/handoff]]） |
| 3 | skill | 声明+运行时 | SKILL.md 渐进式披露 |
| 4 | tool 内置 | 运行时 | read/grep/ls/find/bash/write/edit |
| 5 | tool 自定义 | 声明+运行时 | 本地 `local:`（随 agent 走，builtin 演示）+ 宿主 `python:`（docs/tutorials/tutorial/demos/12_custom_tool.py） |
| 6 | mcp | 声明式 | `mcp:server__tool`，宿主注入；不进 builtin，接线见 examples |
| 7 | read_only / write 分层 | 声明 | 权限两级 |
| 8 | memory / knowledge | 运行时 | 记忆检索 + 知识库 |
| 9 | procedural memory | 运行时 | git-as-memory（RepoStore） |
| 10 | approval（HITL） | 运行时 | bash 破坏性 → 审批挂起（[[guardrails/policy]]） |
| 11 | as_subagent profile | 声明 | 可被 `ref:agent` 引用，只读可并行 |

> **为什么 builtin 不声明 `python:` / `mcp:`**：`load_all` 对解析失败的 ref **没有降级**
> ——import 失败直接 `ResolveError` 中断整个加载。所以 builtin 不用 `python:` / `mcp:`
> （宿主没提供就崩），但**可以用 `local:`**——工具实现随 agent 目录走，单机可加载。
> 宿主工具的接线方式见 `docs/tutorials/tutorial/demos/12_custom_tool.py`。

## Agent 目录

### 编码开发（核心 8 个）

| agent | 职责 | 权限 | 演示点 |
| --- | --- | --- | --- |
| orchestrator | 拆任务、并行委派、汇总 | read_only | as_tool、as_subagent、并行 fan-out |
| architect | 架构 / 技术方案 | read_only | 只读、knowledge（设计规范） |
| ui-designer | UI / 交互设计 | read_only | skill（design-system） |
| researcher | 调研：查资料 / 读文档 | read_only | memory / knowledge 检索 |
| coder | 写代码 | write | write/edit、procedural memory、HITL |
| code-reviewer | 审查质量 / 安全 | read_only | skill（sast-review）、handoff→fixer（**已有**） |
| fixer | 修复 | write | write、被 handoff（**已有**） |
| test-ops | 测试 + 运维 | write | bash（pytest/docker）、HITL |

### 日常工作（辅助 4 个）

| agent | 职责 | 权限 | 演示点 |
| --- | --- | --- | --- |
| data-analyst | 数据分析 | write | bash（分析）、local 工具（calc）、skill（data-analysis）、as_subagent |
| writer | 文档 / 文案 | write | write |
| triage | 分流路由 | read_only | 纯 handoff 到各领域 |
| agent-optimizer | Agent 自优化（RSI） | write | 读 harness.yaml + diff + edit、procedural memory |

## 覆盖矩阵

```
        orch arch ui  res coder cr  fixer test-ops data writer triage opt
as_tool  ✓    ·   ·   ·   ·    ·   ·    ·        ·    ·      ·      ·
handoff  ·    ·   ·   ·   ·    ✓   ✓    ·        ·    ·      ✓      ·
skill    ·    ·   ✓   ·   ·    ✓   ·    ·        ·    ·      ·      ·
builtin  ✓    ✓   ✓   ✓   ✓    ✓   ✓    ✓        ✓    ✓      ✓      ✓
custom   ·    ·   ·   ·   ·    ·   ·    ·        ✓    ·      ·      ·
read_ol  ✓    ✓   ✓   ✓   ·    ✓   ·    ·        ·    ·      ✓      ·
memory   ·    ·   ·   ✓   ·    ·   ·    ·        ✓    ·      ·      ·
proc.mem ·    ·   ·   ·   ✓    ·   ·    ·        ·    ·      ·      ✓
HITL     ·    ·   ·   ·   ✓    ·   ·    ✓        ·    ·      ·      ·
as_sub   ✓    ✓   ✓   ✓   ·    ·   ·    ·        ✓    ·      ·      ·
```

> `mcp` 不在此矩阵——它是宿主能力，不进 builtin；接线见 `docs/tutorials/tutorial/demos/12_custom_tool.py`。
> `custom`（`local:`）由 data-analyst 演示。

## 两条主线

### ① 开发流水线（orchestrator 委派 + handoff 接力）

```text
orchestrator（as_tool，可并行）
  ├─ researcher 调研
  ├─ architect 出方案
  └─ data-analyst 分析
        ↓ 汇总后
coder 写代码
  → code-reviewer 审查
      → fixer 修复（handoff）
  → test-ops 跑测试 + 部署
```

### ② 分流（triage 纯 handoff）

```text
triage → 编码问题 → 开发流水线
       → 数据问题 → data-analyst
       → 运维问题 → test-ops
       → 其他     → 通用 assistant
```

## 设计约束

- **命名**：每个 agent 的目录名 = `name`（handoff target / registry key 用它）。
- **builtin 不声明 `python:` / `mcp:` / `http:`**：宿主没提供时解析失败会中断整个加载。
  `local:` 可以用（工具随 agent 目录走，单机可加载）；宿主工具接线见
  `docs/tutorials/tutorial/demos/12_custom_tool.py`。
- **只读子 agent 可并行**：orchestrator 引用的 researcher / architect / data-analyst 声明
  `as_subagent.read_only=true`，父能并行 fan-out（[[orchestration/subagent]]）。
- **写权限即触发 HITL**：coder / fixer / test-ops 的 bash 是破坏性工具，走审批护栏
  （[[guardrails/policy]]）。

## 分期

| 期 | agent | 覆盖 |
| --- | --- | --- |
| **MVP** | orchestrator / coder / code-reviewer / fixer / test-ops / researcher / data-analyst / triage | 矩阵里 10 点（仅 mcp 是宿主能力，不在 builtin） |
| **二期** | architect / ui-designer / writer / agent-optimizer | ui-skill 等更多 skill、RSI |

## 相关

- [[evaluation/harness]]（目录格式）
- [[SecGoferServer/agents]]（供给模型：builtin + 每用户）
- [[orchestration/subagent]]（as_tool）
- [[runtime/handoff]]（handoff）
- `docs/tutorials/tutorial/demos/12_custom_tool.py`（custom tool 接线示例）
