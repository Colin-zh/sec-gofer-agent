---
tags: [evaluation, design, harness]
所属模块: src/sec/harness/loader.py
status: implemented; load/save/diff + RuntimePolicy
---

# Harness（可版本化的 Agent 配置）

> ✅ **已实现**：`loader.py`（load/save）、`diff.py`（字段级差异）、`RuntimePolicy` 进 `AgentDefinition`。
> ⏸ 只剩「`Turn` 持有 `AssembledRun`」与 RSI 驱动的搜索（P4，平台侧）。
>
> 上游：[[agent/definition]]（`AgentDefinition`）、[[runtime/assembly]]（`AssembledRun`）
> 下游：[[rsi/bounds]]（哪些字段可搜）、[[evaluation/report]]（`diff`）

## 职责

把「一份 Agent 的完整配置」——system prompt、工具、技能、命令、运行时策略——作为**一个可进 git、可 diff、可分享的单元**。

**不做的事**：

| 不做 | 归属 |
| --- | --- |
| 决定改什么 | [[rsi/bounds]]（搜索边界）+ 调用方的 RSI 循环 |
| 保存历史版本 / 回滚 / 灰度 | 平台 |
| 解析资源（工具实例、连接） | [[runtime/resolver]] |

Harness 是**纯数据**。它的价值在于「可比较」，不在于「可执行」。

## 核心抽象：一条四阶段链

```text
Harness              磁盘目录：YAML + Markdown + 资源目录树
  │ load()           可进 git、可 bash diff
  ▼
AgentDefinition      frozen dataclass：声明式、可序列化、可进 DB/API
  │ assemble()       解析 ResourceRef → Tool 实例
  ▼
AssembledRun         运行时对象：registry + selected_skills + corpora + policy
  │ ＋ (task, user_appended)
  ▼
Turn                 一次 run_loop 的完整输入
```

| 阶段 | 可序列化 | 可 diff | 谁产出 |
| --- | --- | --- | --- |
| `Harness` | ✅ 目录 | ✅ 文本 diff | 人 / RSI |
| `AgentDefinition` | ✅ JSON | ✅ 字段 diff | `Harness.load()` |
| `AssembledRun` | ❌ | ❌ | `assemble()` |
| `Turn` | ❌ | ❌ | `runner` |

**关键点：这个抽象已经存在了 90%。**

`AssembledRun` 现在的字段就已经覆盖了 Harness 的全部内容：

| Harness 内容 | `AssembledRun` 里的位置 |
| --- | --- |
| system prompt | `definition.instructions` |
| 工具 | `registry` |
| 技能 | `selected_skills` + `skill_tool` |
| 命令 | `registry`（bash 等内置） |
| 运行时策略 | `corpora` / `knowledge_top_k` / `definition.policy` |

所以 Harness 的工作量在**序列化（目录形态）**，不在新建一套运行时概念。

## 与 handoff 同构

两者共享同一条不变量：

> **一次 `run_loop` 只能读一个 `AssembledRun`。**

| | handoff | Harness 版本切换 | A/B 测试 |
| --- | --- | --- | --- |
| 换什么 | `AssembledRun` → 另一个 | `Harness` v1 → v2 | 同左 |
| 时机 | run **中途** | run **之前** | run **之前** |
| 靠什么表达 | `HandoffRequest` | 目录 revision | `Candidate` |
| 往 session 写历史 | ✅ **必须** | ❌ 禁止 | ❌ 禁止 |
| 可逆 | ❌（已写进 tool_result） | ✅ | ✅ |

**两处「不同理」，不能硬塞一起：**

1. **写不写历史**：handoff 必须往 session 追加 user 消息（目标 agent 要知道干什么）；A/B 两个 run 必须各自独立 session，否则互污染。所以 `Turn.handoff()` 不能被 A/B 复用——共享的是 `AssembledRun`，不是 `Turn`。
2. **可逆性**：harness 版本可以反复试；handoff 一旦发生就被历史固化（续跑的模型能看到 `[handoff to X]`）。

## 现状：抽象存在，但没连起来

### 缺口 1：两条装配路径产出不同结构

```python
# runner.py —— handoff 走这条
current_registry = request.target.registry()          # Agent 实例 → ToolRegistry

# assembly.py —— 初始 agent 走这条
assembled = assemble(definition, resolver=..., host=...)   # 声明 → AssembledRun
```

两者产物**都是 `ToolRegistry`**，但表达能力不同：`AgentDefinition` 路径能表达 `bindings.skills` / `bindings.knowledge` / `policy.memory`，`Agent.registry()` 表达不了。

结果：**用 definition 定义的初始 agent，交接后会降级成 `Agent` 的能力**。

这**不是 bug**——`HostResources.agents: Mapping[str, Agent]` 是有意的权限边界（见 [[runtime/assembly]]）。但「交接后能力降级」这件事应该显式化，而不是藏在 `request.target.registry()` 这一行里。

### 缺口 2：`AgentDefinition` 缺 `RuntimePolicy`

```python
# 现在：运行时策略在 run() 的参数里
run(..., max_steps=10, max_handoffs=3)

# 应该：它是 agent 的属性
AgentDefinition(..., runtime=RuntimePolicy(max_steps=10, max_handoffs=3))
```

**为什么这是缺口**：同一个 definition 在不同调用点可以传不同的 `max_steps`，那它就不是同一个 agent。定义不完整 → Harness 目录无法表达「这个 agent 的预算」。

细节见 [[agent/definition]] 的「已知缺口」。

## 快速上手

内置示例在 `src/sec/harness/`（`code-reviewer` 只读审查 + `fixer` 有写权限，两者用 handoff 连线）：

```python
from sec.harness.loader import load_all

agents = load_all("src/sec/harness")
reviewer = agents["code-reviewer"]

# definition：可序列化 / 可 diff
reviewer.definition.bindings.handoffs    # (HandoffBinding(alias='fixer', ...),)
reviewer.definition.bindings.skills      # (SkillBinding(alias='sast-review', ...),)

# agent：可执行（registry 里才是模型真正看到的工具）
{t.spec.name for t in reviewer.agent.registry().tools}
# {'read','ls','grep','find','load_skill','read_skill_file','transfer_to_fixer'}

# runtime.yaml → 直接喂给 run()
result = await run(
    settings,
    reviewer.agent.registry(),
    reviewer.definition.instructions,
    "审查 src/sec/utils/paths.py 的路径穿越防护",
    store=store,
    **reviewer.run_kwargs(),        # {'max_steps': 12, 'max_handoffs': 1}
)
```

跑完整演示（不需要 API key 的部分）：

```bash
uv run python docs/tutorials/tutorial/demos/10_harness.py          # 只打印结构
uv run python docs/tutorials/tutorial/demos/10_harness.py --run    # 真实跑一轮（需要 .env）
```

**加载规则（`loader.py` 强制）**：

| 规则 | 原因 |
| --- | --- |
| handoff 目标必须在**同一个 root** 下 | 目录树的父级就是权限边界，不跨树找目标 |
| **拒绝循环 handoff**（A↔B） | `Agent.handoffs` 是 frozen 字段，循环无法构造 |
| `load_agent` 只读**闭包**，`load_all` 才读全部 | 单个加载不该被无关目录的坏 yaml 传染 |
| `load_all` 严格（坏目录报错），`load_agent` 只报自己的错 | 全量加载要一次暴露所有问题；精确加载要能隔离 |
| `builtin:*` 不进 `Agent.tools` | `ToolRegistry` 重名会抛 `ValueError`；内置由 `read_only` 开关控制 |
| `read_only=true` 时校验内置白名单 | 声明了永远拿不到的工具应当立即失败 |
| `schema_version != 1` 直接拒绝 | 显式演进，不静默降级 |

## 目录形态

一个 Agent 一个目录，**而不是一个巨型 YAML**——因为技能正文是 Markdown、资源是文件树，塞进 YAML 会失去可读性和 diff 质量。

```text
harnesses/code-reviewer/
├── harness.yaml            # schema_version / id / name / description / tools / skills / handoffs
├── instructions.md         # system prompt（harness.yaml 的 instructions: 引用）
├── runtime.yaml            # read_only / max_steps / max_handoffs（runtime: 引用）
├── tools/                  # 可选：本地工具实现（tools: 里用 local: 引用）
│   └── calc.py             # @tool 装饰的函数 → 模块级 Tool
└── skills/
    └── sast-review/
        └── SKILL.md        # 渐进式披露的技能正文
```

`harness.yaml` 的最小内容：

```yaml
schema_version: 1
id: code-reviewer
name: code-reviewer
description: 审查代码质量与安全问题的专家
instructions: instructions.md          # 相对路径，正文在独立文件
runtime: runtime.yaml
tools:
  - ref: builtin:read
    alias: read                         # 可覆写模型可见名
  - ref: local:calc.py:calc             # agent 本地工具（tools/calc.py）
skills:
  - dir: skills
handoffs:
  - target: fixer                       # 只能引用同一 root 下的 agent
```

**为什么 `instructions` 是独立文件而不是 YAML 里的字符串**：

| 方案 | 问题 |
| --- | --- |
| 内联进 `harness.yaml` | 多行字符串 diff 噪音大；RSI 改动难读 |
| **独立 `instructions.md`** | 纯文本 diff；可以贴进 PR review；编辑器语法友好 |

**资源引用的落盘形式**：`harness.yaml` 的 `tools:` 列表只声明 `ResourceRef`（`builtin:read` /
`python:host:calc` / `mcp:github__issue` / `local:calc.py:calc`）。**除 `local:` 外不落盘实现
代码**——内置/宿主工具 Harness 只「选」不「写」。`local:` 是唯一例外：实现随 agent 目录走
（见下），这是 [[rsi/bounds]] 里 `pinned` 的直接来源。

## agent 本地工具（`local:` namespace）

Agent 目录可以自带工具实现（`tools/` + `local:` 引用），用于：

1. **用户自定义 agent**：除了引用内置/宿主工具，还能随 agent 一起发布自己的专属工具。
2. **RSI**：优化器能生成工具文件，随 harness 一起版本化、diff。

### 与 `python:` 的区别

| | `local:` | `python:` |
| --- | --- | --- |
| 模块来源 | agent 目录的 `tools/` | 宿主 import（`importlib.import_module`） |
| 归属 | 随 agent 走（可 git / 可 diff / 可 RSI 改） | 宿主，与 agent 无关 |
| 单机可加载 | ✅ | ❌（宿主没提供就 `ResolveError`） |

### 加载机制

`loader` 用 `importlib.util.spec_from_file_location` 从 `<agent>/tools/<file>` 加载模块
（合成唯一模块名 `sec.harness._local.<agent>.<file>`），再 `getattr(<qualname>)`。
**不碰 `sys.path`**（避免跨 agent 污染）。工具文件应自包含：可 import `sec` / 标准库，
不支持 import 同目录兄弟文件。

### 信任边界（决策 A）

`local:` 工具在 **load 期执行**（`exec_module` 跑模块顶层代码），早于审批护栏。
**假设：agent 作者 = 可信主体**（本地单用户 / 企业内可信用户）。多租户 SaaS 需要
沙箱（`@tool(isolated=True)` 子进程），暂不做。

## 关键决策

### 决策 1：Harness 是 `AgentDefinition` 的容器，不是新概念

| 方案 | 问题 |
| --- | --- |
| 新建一套 YAML schema（与 `AgentDefinition` 并行） | 两份真值来源，必然漂移 |
| **Harness = `AgentDefinition` 的序列化形态** | 单一真值；`schema_version` 已为演进而留 |

`AgentDefinition.schema_version` 已经存在（默认 1），那正是为「磁盘格式演进」准备的。Harness 只是给它加一个目录布局。

### 决策 2：从 `AssembledRun` 反推 Harness，不先设计目录格式

| 顺序 | 后果 |
| --- | --- |
| 先设计目录 → 再倒逼运行时 | 目录里的字段运行时用不上，或运行时需要的没地方放 → 返工 |
| **先冻结运行时 → 再序列化** | `AssembledRun` 已稳定且有测试，反推是无损的 |

具体动作：`Turn` 收敛成持有 `AssembledRun`，而不是散着 `registry` + `prompt`。这一步同时消掉 handoff 的 3 个 loop-carried 变量。

### 决策 3：handoff 目标仍然给 `Agent`，不给 `Harness`

`HostResources.agents: Mapping[str, Agent]` 是**权限边界**：SDK 不替宿主决定「交接目标的工具集长什么样」。

改成 `Mapping[str, Harness]` 会让 SDK 承担「给目标分配权限」的责任——一旦 SDK 能 `load()` 一个目录并授权运行，目录本身就是权限声明，这是安全模型的根本改变。

**结论**：Harness 用于**版本化与 diff**，不用于**授权**。授权仍然由宿主的 `HostResources` 决定。

### 决策 4：`instructions` 用独立文件

见上文目录形态的对比表。**收益**：diff 可读性、PR review 友好、编辑器支持。**代价**：多一次文件读取（可忽略）。

### 决策 5：`local:` 工具信任用户（决策 A）

agent 本地工具在 load 期执行代码，早于审批护栏。当前部署形态是「反代注入 user_id、无登录」
的受控环境，**假设 agent 作者 = 可信主体**。多租户 SaaS 化时再引入沙箱（`@tool(isolated=True)`
子进程执行器是现成的底子）。

## 未实现

| 项 | 期 | 说明 |
| --- | --- | --- |
| ✅ `load_all()` / `load_agent()` | 已实现 | `src/sec/harness/loader.py`；目录 → `LoadedAgent(definition, agent, runtime)` |
| ⏸ `Harness` / `HarnessId` 类型 | P3.5 | loader 目前不接受「版本号」，只接受路径 |
| ⏸ `save()` | P3.5 | 反向写回目录（技能是文件树，要能写出） |
| ⏸ `Harness.diff(a, b)` | P3.5 | 输出按 `bounds` 分组的字段差异 |
| `RuntimePolicy` 进 `AgentDefinition` | P3.5 | 前置：见 [[agent/definition]] 的缺口 |
| `Turn` 持有 `AssembledRun` | P3.5 | 前置：消掉 handoff 的 3 个 loop-carried 变量 |
| `run(agent, task)` 入口 | P3.5 | 现在仍要传 `registry` + `instructions` 两个碎片 |
| 技能目录的进出租 | P3.5 | 技能是文件树，`save()` 要能写回 |

**不做**：`Harness` 的 HTTP 服务、数据库存储、版本号分配——那些是平台。

## 参考分析

| 框架 | 借鉴点 | 不抄 |
| --- | --- | --- |
| **DSPy** | 「程序 = 声明 + 配置」，配置可被优化器改写；签名（signature）与实现分离 | 优化器与运行时强耦合 |
| **OpenAI Evals** | YAML 声明式定义、`schema_version` 显式演进 | 只覆盖评测、不覆盖 agent 配置 |
| **LangChain Hub / Prompt 版本化** | prompt 作为独立可 diff 的文本单元 | 平台托管、格式不透明 |
| **Claude Agent Skills** | 技能 = 目录 + `SKILL.md`，渐进式披露 | 无版本/无 diff 概念 |

## 对应实现

> `src/sec/harness/loader.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 61 | `class HarnessError` | 目录不规范、字段非法、引用缺失。 |
| 66 | `class RuntimeConfig` | `runtime.yaml` 的**原始内容**（加载期中间结构）。 |
| 82 | `class LoadedAgent` | 一个目录加载出来的两副面孔。 |
| 396 | `def load_all` | 加载 `root` 下**所有** agent（严格：任何坏目录都报错）。 |
| 430 | `def save` | 把 `LoadedAgent` 写回目录（`directory` 默认原地覆盖）。 |
| 494 | `def load_agent` | 加载**一个** agent 及其 handoff 闭包。 |

## 相关

- [[rsi/bounds]]（Harness 的哪些字段可被 RSI 搜索）
- `docs/tutorials/tutorial/demos/10_harness.py`（可运行演示）
- [[evaluation/评估总览]]
- [[evaluation/report]]（`diff` / `Candidate`）
- [[agent/definition]]（`AgentDefinition` 与 `RuntimePolicy` 缺口）
- [[agent/bindings]]（`ResourceRef` / `ToolBinding`）
- [[runtime/assembly]]（`AssembledRun` / `HostResources`）
- [[runtime/handoff]]（同构的另一半）
