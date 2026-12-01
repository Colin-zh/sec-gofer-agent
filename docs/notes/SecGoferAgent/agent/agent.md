---
tags: [agent, design, core]
所属模块: src/sec/agent/agent.py
---

# Agent 设计

> 对应源码：`src/sec/agent/agent.py`（✅ 已实现；`handoffs` 路由待 P4-3）

## 目标拆分：运行对象与可序列化定义

本文主体记录的是**当前实现**：`Agent` 同时承载声明字段、可执行 `Tool` 对象及 `run()` 门面，`Agent.run()` 直接组装工具注册表并委托当前 runner。它不是已实现的纯声明模型。

目标架构将编程式运行对象与可持久化定义分开：

- [[agent/definition]]：`AgentDefinition` 是可验证、可序列化的领域声明，不持有函数、provider、数据库连接或运行实例。
- [[agent/bindings]]：typed bindings 将工具、技能、知识库与 handoff 声明为受约束的引用；解析后的具体版本和授权边界归 runtime。
- [[runtime/运行总览]]：`RuntimeRunner` 对每次 run 解析依赖、装配运行时并执行；状态与恢复契约见 runtime 组件页。

此拆分**已实现**：编程式 `Agent`（本文）与可串行化 `AgentDefinition`（[[agent/definition]]）并行，`run_definition()` 负责装配后执行。

### 目标编程式 Agent 的边界

代码 Agent 允许持有可执行 Tool 和本地资源来源，不要求先创建平台资源 ID。Agent.run 委托同一 Runtime，不能与声明式路径形成两个执行引擎。它不是每-run 状态对象，不保存当前用户、活动任务或可变注册表；并发执行独立装配。

持久 AgentDefinition 的字段以 [[agent/definition]] 为准，typed bindings 以 [[agent/bindings]] 为准。不能把闭包、Tool executor 或客户端自动序列化为可发布定义；导出依赖必须显式映射到可重建的受信任资源引用，否则失败。

**认知层组件只有一个入口 `run(cognition=...)`**（`memory=` / `procedural=` 已删除）。`Agent.skills` 派生出的 `Procedural` 由 `Agent._compose()` 合并进 `Cognition`，所以纯技能场景（没有数据库）也能跑。见 [[cognition/api]]。

### 当前 read_only 的真实范围

当前 read_only 只收窄默认内置工具，不过滤调用方自定义 tools 或 extra_tools，因此不是“全部工具只读”的保证，也不控制长期记忆写入。护栏只有显式注册后才生效，声明本身不保证审批已接入。目标能力限制应覆盖所有来源且与记忆维护、规则维护分别建模；完整默认值仍待 [[agent/Agent总览]] 列出的决策确认。

## 当前职责与历史判据

**Agent 是这张名片：我是谁、我能做什么、我能转给谁。**

```
   Agent（名片：name / instructions / description / tools / handoffs / read_only / skills）
      ↓ 委托（run）
   Runner（一次运行：settings + cognition + bus + user_id）
      ↓ 调用
   Loop（模型—工具闭环）
```

**字段归属判据**（仍然成立）：

> **能写进 YAML 的才是名片；写不进去的属于运行时。**

```yaml
# agent.yaml —— 这张名片应该能独立存在、被比较、被序列化
name: code-reviewer
instructions: 你是资深代码审查员。先定位，再读上下文，最后只列真实问题。
description: 审查代码质量与安全问题的专家
tools: [review_file, line_count]      # 自定义工具（内置的不用写）
handoffs: [fixer]
read_only: false                      # false=全部 7 个内置工具 / true=只读 4 个
```

客户端对象和 Memory 服务不能直接写入声明；但 `max_steps: int` 可以序列化，其归运行设置是配置职责和单一权威来源的选择，不是“写不进 YAML”。代码 Agent 的 Tool 字段同样不是纯声明。目标按职责、生命周期和可重建性区分字段。

## 核心抽象

```python
import threading

from sec.cognition.procedural import ProceduralContext


@dataclass(frozen=True, slots=True)
class Agent:
    """Agent 名片：我是谁、我能做什么、我能转给谁。不含任何运行时配置。"""

    name: str                                  # 唯一标识（handoff 工具名 / 进度标识）
    instructions: str                          # system prompt
    description: str = ""                      # 一句话能力描述（handoff 时给别的 agent 看）
    tools: tuple[Tool, ...] = ()               # 自定义工具（函数 / MCP / subagent 统一 Tool）
    handoffs: tuple[Agent, ...] = ()           # 可交接目标
    read_only: bool = False                    # True → 内置工具收窄到只读的 4 个

    def __post_init__(self) -> None:
        _validate_name(self.name)              # 非空 + ^[a-zA-Z0-9_-]{1,64}$
        _validate_unique_handoff_names(self)   # 只查重名，不查环
        if self.handoffs:
            raise NotImplementedError("handoffs 待 P4-3 实现（loop 路由）")

    async def run(
        self,
        task: str,
        *,
        # ---- 运行时：怎么跑（不属于名片）----
        settings: Settings,                                    # 模型 / max_steps / 压缩阈值
        memory: Memory | None = None,                          # 记忆门面（基础设施，多 agent 共享）
        bus: EventBus | None = None,                           # 事件总线（挂观测）
        user_id: str = "local",                                # 身份：会话归属 + 记忆 scope
        session_id: str | None = None,                         # 续跑已有会话
        store: SessionStore | None = None,
        context_manager: ContextManager | None = None,
        provider: ModelProvider | None = None,                 # 覆盖 settings 构造的 provider
        extra_tools: tuple[Tool, ...] = (),                    # 追加工具（MCP / 动态注册）
        procedural_context: ProceduralContext | None = None,   # 技能选择 / workspace
        memory_maintenance_threshold: int | None = None,
        procedural_maintenance_threshold: int | None = None,
        cancel: threading.Event | None = None,                 # 中断请求
    ) -> RunResult:
        """组装 registry → 委托 runner.run（不实现执行循环）。"""
        registry = ToolRegistry()
        for tool in (*self.tools, *extra_tools):
            registry.register(tool)
        return await runner_run(
            settings,
            registry,
            self.instructions,
            task,
            bus=bus,
            provider=provider,
            session_id=session_id,
            store=store,
            context_manager=context_manager,
            cognition=self._compose(cognition),   # 合并 skills 派生的 procedural
            procedural_context=procedural_context,
            user_id=user_id,
            memory_maintenance_threshold=memory_maintenance_threshold,
            procedural_maintenance_threshold=procedural_maintenance_threshold,
            cancel=cancel,
        )
```

### 字段 vs 运行时参数的分界

| 归属 | 判据 | 例子 |
| --- | --- | --- |
| **Agent 字段**（7 个） | 能写进 YAML 的纯声明 | `name` / `instructions` / `description` / `tools` / `handoffs` / `read_only` / `skills` |
| **`settings`** | 部署决策（用哪个模型、多少预算） | `model` / `max_steps` / 压缩阈值 |
| **`run()` 直接参数** | 本次运行的环境与身份 | `cognition` / `bus` / `user_id` / `session_id` / `cancel` |

### `skills` —— 渐进式披露的一行入口

```python
agent = Agent(name="reviewer", instructions="...", skills="./skills")
```

内部自动完成三件事（不用手写 `make_skill_tool`）：

| 层 | 机制 |
| --- | --- |
| ① 目录 | `agent.procedural` 由 `skills` 派生 → 每 turn 注入 `## Available skills` |
| ② 正文 | `registry()` 自动注册 `load_skill`（`skill_name` 带 `enum`） |
| ③ 资源 | 自动注册 `read_skill_file`（限制在技能包内） |

**为什么不放进 `AgentDefinition` 那条路**：两个入口对称——`Agent.tools` ↔ `bindings.tools`，
`Agent.skills` ↔ `bindings.skills`。详见 [[agent/bindings]]、`docs/tutorials/tutorial/07-skills.md`。

**预加载（强制用某个技能）不进 `Agent`**，它属于「本次任务」：

```python
await agent.run(task, settings=s,
                procedural_context=ProceduralContext(selected_skills=("code-review",)))
```

### 内置工具默认全加载（`read_only`）

`tools/builtins/` 的 7 个工具**不用每次声明**，默认全在：

| `read_only=` | 得到 | 适用 |
| --- | --- | --- |
| `False`（默认） | `read` / `ls` / `grep` / `find` / `bash` / `write` / `edit` | 编码 Agent、能动手的助手 |
| `True` | `read` / `ls` / `grep` / `find` | 只读场景（问答、审查、分析） |

```python
Agent(name="coder", instructions="...")                    # 7 个全给
Agent(name="analyst", instructions="...", read_only=True)  # 只读 4 个
```

#### 默认给破坏性工具，安全吗？

当前有能力可见性与审批两层约束，二者均重要；不给不需要的能力与实际授权/审批不能互相替代。

```python
bus = EventBus()
Guardrails.from_preset("input_safety").register(bus)   # 自带 ReadOnlyApprovalPolicy
```

实测：默认全开的 Agent 试图 `write` 时——

```
调工具: write({'path': 'hello.txt', 'content': 'hi'})
结果:   [blocked] 危险操作需人工审批
approval_pending: True
```

**两道闸门**：

| 闸门 | 作用 | 怎么开 |
| --- | --- | --- |
| `read_only`（能力层） | 干脆不给写工具 | `Agent(read_only=True)` |
| `ToolCallApproval`（审批层） | 给了也拦住，等人工放行 | `Guardrails.from_preset(...).register(bus)` |

前者是「这个 Agent 不需要动手」，后者是「需要动手但要人看着」。
**两者不互相替代**：只读 Agent 仍然可能被注入攻击，审批仍然要开。

#### 为什么 `read_only` 是 `Agent` 字段

它是「我能做什么」的一部分——同一张名片，`read_only=True/False` 就是两个能力的 Agent。
而且它**能写进 YAML**（`read_only: true`），符合名片判据。

### 为什么删掉 `model` / `memory` / `max_steps`

| 原字段 | 去向 | 理由 |
| --- | --- | --- |
| `model: ModelProvider` | `Settings` | 客户端对象（含 api_key、重试策略），不可序列化、不可比较 |
| `max_steps: int` | `Settings` | **`Settings.max_steps` 已存在**——放 Agent 会出现「谁是权威」 |
| `memory: Memory` | `run()` | DB 连接池 + Embedder + Provider 的组合，**多个 agent 共享一份** |

**`max_steps` / `model` 的问题不是「属于运行时」，而是「已经有主了」**。旧设计里
`run()` 要写 `max_steps=max_steps or self.max_steps`，而 `runner` 里再来一次
`max_steps if max_steps is not None else settings.max_steps`——**三个来源合并一个值**。

删掉后只有一个来源：`Settings`。

```python
# 不同 agent 用不同模型/预算 → 用不同 Settings 实例，不改 Agent 定义
strong = Settings.from_env(openai_model="gpt-5", max_steps=30)
cheap = Settings.from_env(openai_model="gpt-4o-mini", max_steps=5)

await reviewer.run(task, settings=strong, cognition=cognition)
await summarizer.run(task, settings=cheap, cognition=cognition)
```

**`memory` 为什么不能是字段**：它不是「配置」，是基础设施。

```python
cognition = Cognition(memory=Memory(embedder, db, provider), knowledge=kb)   # 一个 DB 连接池

reviewer = Agent(name="reviewer", instructions="审查代码")   # 不持有 memory
fixer = Agent(name="fixer", instructions="修复问题")          # 同一份 memory

await reviewer.run(task, settings=settings, cognition=cognition)
await fixer.run(task, settings=settings, cognition=cognition)       # ← 共享，不是各自构造
```

若放 Agent：要么每个 agent 构造一份（重复连接池），要么传引用（那 `Agent` 就不是纯数据了——
不能进 YAML、不能 `==` 比较、不能 pickle）。

## 完整样例：四种能力叠加

这个例子同时用上：**带 span 的工具**（异步）、**普通同步工具**、**记忆**、**知识库**（作为工具）、**技能**（procedural）。

### 目录结构

```
project/
├── skills/
│   └── code-review/
│       └── SKILL.md
└── main.py
```

```markdown
<!-- skills/code-review/SKILL.md -->
---
name: code-review
description: 审查代码：安全 → 正确性 → 风格
---
先看安全（注入/密钥/越权），再看正确性（边界/异常），最后风格。
```

### 这是接入的标准形式

下面这段代码是 **Agent 接入的规范形态**——它定义了「一个生产级 agent 长什么样」，
而不是「当前已实现的功能清单」。

- 已实现的 API：直接可用，行为如代码所示
- 未实现的 API（标 🔨）：**形态已定**，实现后无需改动调用方代码

各部分的实现状态：

| 代码段                                      | API                                 | 状态      |
| ---------------------------------------- | ----------------------------------- | ------- |
| `Agent(...)` / `agent.run(...)`          | `sec.agent.Agent`                   | ✅ 已实现 |
| `@tool` + `async with span(...)`         | `sec.tool` / `sec.span`             | ✅ 已实现   |
| `Memory(...)`                            | `sec.cognition.Memory`              | ✅ 已实现   |
| `Knowledge(...)` / `ingest`              | `sec.cognition.knowledge.Knowledge` | ✅ 已实现   |
| `Cognition(memory=..., knowledge=kb)`    | `sec.cognition.Cognition`           | ✅ 已实现   |
| `Retriever(...)` / `RRFFusion`           | `sec.retrieval`                     | ✅ 已实现   |
| `ProceduralStore` / `ProceduralContext`  | `sec.cognition.procedural`          | ✅ 已实现   |
| `EventBus` + `attach(bus)` | `sec.observability`                 | ✅ 已实现   |

### 完整代码

```python
"""code-reviewer：span tool + 同步 tool + memory + knowledge + skills。"""

import asyncio
from pathlib import Path

from sec import Settings
from sec.agent import Agent, EventBus
from sec.guardrails import Guardrails
from sec.cognition import Memory
from sec.cognition.knowledge import Document, Knowledge
from sec.cognition.procedural import ProceduralContext, ProceduralStore, SkillSource
from sec.llm import OpenAICompatibleEmbedder, OpenAIProvider
from sec.observability import attach, span
from sec.storage import Database
from sec.storage.models import KnowledgeRow
from sec.storage.vector_store import create_vector_store
from sec.tools import tool
from sec.tools.builtins import grep, ls, make_skill_tool, read


# ---------- ① 异步工具：可以打 span ----------
@tool(read_only=True)
async def review_file(path: str) -> str:
    """审查单个文件的常见问题。"""
    async with span("read_source", target=path):          # 框架看不见：读文件
        text = Path(path).read_text(encoding="utf-8")
    async with span("static_analysis"):                    # 框架看不见：规则扫描
        rules = {"eval(": "避免 eval", "except:": "禁止裸 except"}
        issues = [msg for pat, msg in rules.items() if pat in text]
    return "\n".join(f"- {i}" for i in issues) or "未发现问题"


# ---------- ② 同步工具：用 `with span(...)`（不是 async with）----------
@tool(read_only=True)
def line_count(path: str) -> str:
    """统计文件行数。"""
    with span("count_lines", target=path):
        with open(path, encoding="utf-8") as f:
            return str(sum(1 for _ in f))


async def main() -> None:
    settings = Settings.from_env()
    provider = OpenAIProvider(
        api_key=settings.openai_api_key or "",
        model=settings.openai_model,
        base_url=settings.openai_base_url,
    )

    db = Database("sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    embedder = OpenAICompatibleEmbedder.from_settings(settings)

    # ---------- ③ 知识库：独立构造 + 灌入（检索统一走 Memory，见「接入要点 2」）----------
    kb = Knowledge(create_vector_store(embedder, db, KnowledgeRow), db)
    await kb.ingest(
        Document(
            document_id="coding-standard",
            text="1. 禁止裸 except。\n2. 公共函数必须有 docstring。",
            corpus="policy",
        )
    )

    # ---------- ④ 技能：文件型，渐进加载 ----------
    procedural = ProceduralStore(
        skills=SkillSource(directories=[Path("./skills")]),
    )

    # ---------- 记忆：统一管理 semantic + episodic + knowledge + procedural ----------
    memory = Memory(
        embedder,
        db,
        provider,
        procedural=procedural,       # 行为资源（加载式，注入 system prompt）
        knowledge=kb,                # 知识库（检索式，注入 evidence）
    )

    # ---------- Agent 定义 ----------
    reviewer = Agent(
        name="code-reviewer",
        instructions=(
            "你是资深代码审查员。先用 ls/grep 定位，再用 read 看上下文。"
            "编码规范会作为证据自动提供；最后只列真实问题，给出 文件:行号。"
        ),
        description="审查代码质量与安全问题的专家",
        tools=(
            ls, grep, read, review_file, line_count,
            make_skill_tool(procedural.skills),   # ← 模型按需加载技能正文
        ),
    )

    # ---------- 观测 + 护栏（旁路，与 Agent 无关）----------
    bus = EventBus()
    attach(bus)                                            # 指标 + 追踪（一行）
    Guardrails.from_preset("input_safety").register(bus)   # 输入安全 + 人工审批闸门

    # ---------- 运行 ----------
    result = await reviewer.run(
        "审查 src/sec/agent/loop.py 的异常处理，并对照编码规范",
        settings=settings,                    # ← 模型 / max_steps 在这里（名片里没有）
        cognition=cognition,                  # ← 认知层是基础设施，运行时注入
        provider=provider,                    # 复用上面给 Memory 的那个实例
        bus=bus,
        user_id="alice",
        procedural_context=ProceduralContext(selected_skills=("code-review",)),
        memory_maintenance_threshold=10,      # 每 10 个完整 turn 提炼一次长期记忆
    )

    # ---------- 结果 ----------
    print(result.final.text if result.final else "（无输出）")
    print(f"\n用量：{result.session_totals}")

    # 成本拆分：主对话 vs 辅助调用（摘要 / 抽取 / 门控 / 护栏）
    if result.aux_usage:
        print(f"辅助调用 {len(result.aux_usage)} 次：{[c.kind for c in result.aux_usage]}")

    # 需要人工审批时（WAITING_INPUT），先停在这里；见「接入要点 9」
    if result.approval_pending:
        print(f"\n⏸ 等待审批：session={result.session_id}")

    print("\n" + bus.tracing.render_tree())   # 单次时间线（含工具入参）
    print(bus.metrics.render_text())          # 跨 run 聚合指标


asyncio.run(main())
```

### 从「跑起来」到「上生产」：5 个必需项

完整样例是**能力演示**，不是生产配置。真正上线前，这 5 项都要加：

| # | 必需项 | 一行代码 | 不加的后果 |
| --- | --- | --- | --- |
| 1 | **护栏** | `Guardrails.from_preset("input_safety").register(bus)` | 提示注入 / PII 外泄 / 危险工具无闸门 |
| 2 | **上下文压缩** | `Settings.from_env(context_compression=True)`（默认开） | 长会话必然超窗，provider 报错 |
| 3 | **成本核算** | `result.aux_usage` 按 `kind` 分组 | 不知道钱花在摘要还是主对话 |
| 4 | **会话续跑** | `run(session_id=result.session_id)` | 进程重启 = 对话作废 |
| 5 | **进度回调** | `attach_progress(bus, agent=..., sink=...)` | 长任务看起来像卡死 |

#### 一项一项说

**① 护栏**（`Guardrails` → `bus`）

```python
from sec.guardrails import Guardrails

bus = EventBus()
Guardrails.from_preset("input_safety").register(bus)   # 4 个 preset 之一
```

可用的 preset：`input_safety` / `output_json` / `sql_guard` / `chat_output`。
生产常用组合：

```python
Guardrails.from_preset(
    "input_safety",
    "output_json",                     # 要求 JSON 输出时
    overrides={"BanList.banned_words": ["公司机密"]},
    llm_provider=provider,             # LLM 式 validator 需要
).register(bus)
```

默认自带 `ToolCallApproval`（`ReadOnlyApprovalPolicy`）——**写操作会挂起等人工**，
这就是 `result.approval_pending` 的来源（见「接入要点 9」）。

**② 上下文压缩**（`Settings`）

```python
settings = Settings.from_env(
    context_window_tokens=128_000,
    max_output_tokens=8_192,
    compression_threshold=0.8,         # 用到 80% 就压缩
    keep_recent_tokens=4_000,          # 最近 4k token 原文保留
)
```

**③ 成本核算**（`RunResult`）

```python
result.session_totals.cost_usd                       # 会话累计
{rec.kind: rec.usage.total_tokens for rec in result.model_calls}   # 按类型拆
```

**④ 会话续跑**（`session_id`）

```python
result = await agent.run(task, settings=settings, user_id="alice",
                         session_id=previous_session_id)
```

**⑤ 进度回调**（`attach_progress`）

```python
class SseSink:
    async def emit(self, progress):
        await queue.put(progress)      # 推给前端

attach_progress(bus, agent=reviewer.name, sink=SseSink())
```

> **这 5 项全挂在 `bus` 或 `Settings` 上，一个都不进 `Agent`**——名片保持干净。

### 实测 trace（mock provider 跑真实工具链）

```text
trace (412ms)
└── run  412ms
    └── turn #1  411ms  stop=stop
        ├── retrieve memory  390ms  1 hits  ok      ← gate 判断 + 三路检索（含知识库）
        ├── review_file({"path": "/tmp/verify_full.py"})  2ms  ok: - 避免 eval - 禁止裸 except
        │   ├── read_source  0ms                    ← 异步工具内的 span
        │   └── static_analysis  0ms
        └── line_count({"path": "/tmp/verify_full.py"})  3ms  ok: 118
```

模型看到的证据（分组渲染，见 [[loop]]）：

```text
[知识库]
- 禁止裸 except。公共函数必须有 docstring。（v1，chunk-0）
```

### 中断与恢复（契约）

**中断**：`run(cancel=threading.Event())`，调用方 `cancel.set()` 请求停止。

```python
import threading

cancel = threading.Event()
task = asyncio.create_task(agent.run("跑一个长任务", settings=settings, cancel=cancel))
await asyncio.sleep(3)
cancel.set()                    # ← 请求中断
result = await task             # session.status = CANCELLED
```

**中断后的状态**（必须保证的五件事）：

| # | 保证 | 为什么 |
| --- | --- | --- |
| 1 | 未完成的 tool_use 补一条 `tool_result(cancelled)` | 否则下次请求 provider 返回 400（assistant tool_calls 无对应 tool 消息） |
| 2 | `session.status = CANCELLED` | 不是 FAILED；`CancelledError` 是 `BaseException`，`except Exception` 捕不到 |
| 3 | dispatch `tool_execution_end(is_error=True)` | 否则 tracing 的 tool span 永久悬空、metrics 不计数 |
| 4 | `RunResult.cancelled = True` | 调用方可区分「正常结束」与「被中断」 |
| 5 | 已完成的消息保留落盘 | 支持续跑 |

**恢复**：`run(session_id=...)` 时，续跑条件包含 `CANCELLED`：

```python
resume_turn = session.status in (FAILED, CANCELLED) and pending_turn_start() is not None
```

模型下次看到 `tool_result(content="cancelled")`，可决定重试或换策略。

**工具侧的行为差异**：

| 工具 | 中断延迟 | 机制 |
| --- | --- | --- |
| 普通 `def` / `async def` | 取决于检查点 | `ctx.cancel.is_set()` 协作式 |
| `isolated=True` | ~1ms | `terminate()` 硬停 |

详见 [[tool]]（中断语义）与 [[executor]]。

### 接入要点（契约）

#### 1. 异步工具 vs 同步工具

| | 异步工具（`async def`） | 同步工具（`def`） |
| --- | --- | --- |
| 执行方式 | 直接在事件循环里 await | `asyncio.to_thread` 抛到线程池 |
| span 语法 | `async with span(...)` | **`with span(...)`** |
| 能否被 `task.cancel()` 中断 | ✅（await 点） | ❌（线程不可 kill） |
| 协作式取消（`ctx.cancel`） | ✅ | ✅ |
| contextvar 传播 | 天然同 Task | 已用 `copy_context()` 传播 |
| 建议 | 异步 IO 库 | 同步库 / CPU 计算 / **需要硬停时用 `isolated=True`** |

**同一个 `span()` API，两种语法**：`def` 用 `with`，`async def` 用 `async with`——不用为了打点改工具类型。

#### 1.1 闭包工具不能 `isolated=True`

```python
def make_kb_tool(kb):                  # ← 闭包（捕获 kb）
    async def kb_lookup(query: str) -> str: ...
    return tool(read_only=True)(kb_lookup)

# 这个工具不能加 isolated=True（闭包不可 pickle，子进程无法 import）
```

`@tool(isolated=True)` 装饰时立即校验并报错。

#### 1.2 `memory` 启用后每 turn 都有一次 gate 调用

`Memory.retrieve` 先调 `MemoryGate.decide`（LLM 判断要不要检索）——**每个 turn 一次 LLM 调用**。

trace 里能看到：

```text
├── retrieve memory  360ms  0 hits  empty    ← gate 的 LLM 调用
```

想省成本时：`MemoryGate(provider=None)` 关闭 gate（始终检索），或用更小/更快的模型。

#### 2. knowledge 是 `Memory` 的检索源，不是 `Agent` 字段

```python
cognition = Cognition(memory=Memory(...), knowledge=kb)   # 统一检索：三源融合
result = await agent.run(task, settings=settings, cognition=cognition)   # Agent 只看到 Cognition
```

**契约**：`Agent` 不持有 `knowledge` 字段——知识库属于「记忆系统」的一个来源。

检索结果按来源分组（[[loop]] 的 `_render_evidence`）：

```text
[知识库]                                  ← knowledge（权威）
- 禁止裸 except。（v1，chunk-0）

[相关记忆]                                ← semantic（偏好）
- [preference | user | high] 用户喜欢简短回复
```

**来源加权**：默认 `knowledge × 1.5`（制度优先于偏好），可覆盖：

```python
Cognition(memory=Memory(...), knowledge=kb, source_weights={"knowledge": 2.0})
```

**按需深查**（可选）：如果模型需要主动多次查同一知识库，再用 [[executor]] 之外的
`source_tool(kb, name="kb_lookup", ...)` 单独暴露成工具——与自动检索并存。

#### 3. skills 通过 `ProceduralContext` 选择，不是 Agent 字段

```python
procedural_context=ProceduralContext(selected_skills=("code-review",))
```

**技能在 `./skills` 目录下，但「知道有哪些」和「加载正文」是两件事**：

| 层 | 内容 | 谁决定 | token 成本 |
| --- | --- | --- | --- |
| ① **发现** | name + description + when_to_use（全部技能） | 自动，总是注入 | 小 |
| ② **正文预加载** | `SKILL.md` 全文（只有选中的） | **调用方**（`selected_skills`） | 大 |
| ③ **正文按需加载** | 模型自己调工具加载 | —— **当前未实现** | 0 |

实测（`ProceduralSnapshot.render()`）：

```text
# selected_skills=()               → 只给元数据
## Available skills (discovery metadata; the full method is loaded only when the caller selects it)
- code-review: 审查代码：安全→正确性→风格
  When to use: 提交前

# selected_skills=("code-review",) → 元数据 + 正文
## Selected skill methods: code-review
Source: skills/code-review/SKILL.md
Version: abc12345

先看安全（注入/密钥），再看正确性（边界/异常）。
```

##### `selected_skills` 的意义

它是**调用方对「确定性」的声明**，三种真实场景：

| 场景 | 例子 | 为什么不能靠模型自选 |
| --- | --- | --- |
| 命令式触发 | 用户输入 `/review` | 用户已明确要这个技能，不该再让模型判断一次 |
| 短技能必用 | 「输出必须是 JSON」类约定 | 不加载就会直接答错，没有「要不要用」的余地 |
| 权限限定 | 该用户只授权 `code-review` | 元数据可以只暴露他有权的，正文也必须限定 |

**默认留空**（`selected_skills=()`）= 只给元数据。确定要用时才填。

##### 模型自主：`make_skill_tool(procedural.skills)`

```python
from sec.cognition.procedural import Procedural, SkillSource
from sec.tools.builtins import make_skill_tool

procedural = Procedural(
    sources=[UserProfile("profiles/USER.md", user_id="alice")],
    skills=SkillSource(directories=[Path("./skills")]),
)

reviewer = Agent(
    name="reviewer",
    instructions="你是代码审查员。需要具体方法时先调 load_skill。",
    tools=(ls, grep, read, make_skill_tool(procedural.skills)),
)
```

模型看到元数据 → 判断需要 → 调 `load_skill(skill_name="code-review")` → 拿到正文。

**两条路并存，语义不冲突**：

| 路径 | 触发 | 何时用 |
| --- | --- | --- |
| `load_skill` 工具（模型自主） | 模型判断 | **默认**：按需加载，省 token |
| `selected_skills=(...)`（调用方指定） | 调用方声明 | 命令式触发 / 短技能必用 / 权限限定 |

两者可同时存在：`selected_skills=("code-review",)` 预注入正文，模型仍能 `load_skill`
加载其它未被选中的技能。

**权限白名单**（多租户）：

```python
make_skill_tool(procedural.skills, allowed=("code-review",))
# 其它技能：即使目录里存在也不可加载，「可加载」清单里也不出现（不回显存在性）
```

**失败路径不抛异常**：未知/未授权技能返回文本（含可加载清单），让模型自己纠正，
不中断 run。

```text
>>> await load_skill.run({"skill_name": "nope"}, ctx)
"未知或未授权的技能 'nope'。可加载：code-review、sql-tuning"
```

> 顺手修了一处旧措辞：`render()` 曾写 "select by name to load the full method"，
> 但那时工具还没实现——现在改成准确描述（"discovery metadata; the full method is
> loaded only when the caller selects it"），工具负责「按需加载」这条路。

**热更新与成本**：技能目录变了（新增/改内容/删除）下一次 `load` 立刻生效——
靠 mtime 指纹缓存，无变化时 ≈1ms/turn（全量扫描 13ms）。
正文剥掉 frontmatter（元数据已单独注入），省 ~50-100 token/技能。详见 [[cognition/procedural/程序记忆总览]]。

##### skills 不作为 `Agent` 字段

技能载体是**文件**（`SKILL.md`），不是对象。放 `Agent` 会出现「文件 vs 字段」双份状态，
且技能随 workspace / 用户变化——属于 [[cognition/procedural/程序记忆总览]]，不属于名片。

#### 4. 观测与护栏通过 `bus` 装配，不进 `Agent` 字段

```python
bus = EventBus()
attach(bus)                          # 指标 + 追踪（一行）
Guardrails.from_preset("input_safety").register(bus)   # 护栏

result = await agent.run(task, settings=settings, bus=bus)

print(bus.metrics.render_text())
print(bus.tracing.render_tree())
```

**契约**：`Agent` 不知道观测/护栏存在。它们订阅同一个 `bus`，属于「运行环境」，不属于「agent 能力」。

这决定了日后加一个新观测器（如 OTel 导出）不需要改任何 `Agent` 定义。

#### 5. 会话续跑：`session_id` 就是断点

`result.session_id` 可以直接传回下一次 `run`——已落盘的树会恢复，不重放开头的 user 消息。

```python
first = await agent.run(task, settings=settings, user_id="alice")

# 进程重启 / 用户回来继续
second = await agent.run(
    "继续刚才的审查",
    settings=settings,
    user_id="alice",
    session_id=first.session_id,      # ← 恢复已有树
)
```

**续跑条件**（内部判断，无需调用方关心）：`status ∈ {FAILED, CANCELLED}` 或
`status == RUNNING` 且树上末尾是 `tool_result`（审批恢复）。

**归属校验**：`session_id` 必须属于同一个 `user_id`，否则视为不存在（返回新会话）。
换 `user_id` 读不到别人的会话——见 [[session]] 与 F1 多租户隔离。

#### 6. 上下文压缩：默认开，靠 `Settings`

```python
settings = Settings.from_env(context_compression=True)   # 默认值
```

超过 `compression_threshold × context_window_tokens` 时自动压缩：
**树层面** append 一个 `summary` 节点 + `firstKeptEntryId`，原始消息仍在树上（可回溯），
不是丢弃。

调参：`context_window_tokens` / `max_output_tokens` / `compression_threshold` / `keep_recent_tokens`。

自定义 estimator 或 summarizer 时传 `run(context_manager=ContextManager(...))`。
详见 [[context]]。

#### 7. 成本核算：`session_totals` 是总数，`model_calls` 是明细

```python
result.session_totals       # 跨 run 累计（DB 持久化）：tokens / cost_usd
result.model_calls          # 本次全部 LLM 调用（含主对话）
result.aux_usage            # 仅辅助调用（排除 kind="chat"）
```

辅助调用指的是：上下文摘要（`context.summarize`）、记忆抽取（`memory.extract`）、
检索门控（`memory.gate`）、护栏校验（`guardrails.validate` / `guardrails.suggest`）。

```python
for rec in result.aux_usage:
    print(f"{rec.kind:24} {rec.usage.total_tokens:>6} tok  {rec.latency_ms:>7.0f}ms")
```

**为什么重要**：一次 run 的钱可能一半花在「判断要不要检索」上。没有 `kind` 分组就查不出来。
详见 [[calls]] 与 [[metering]]。

#### 8. 进度回调：长任务需要 UX 反馈

```python
from sec.agent import attach_progress

class Printer:
    async def emit(self, progress):        # AgentProgress
        print(f"[{progress.agent}] {progress.kind} {progress.detail or ''}")

attach_progress(bus, agent=reviewer.name, sink=Printer())
```

`attach_progress` **也是订阅者**——和 `attach` / `Guardrails.register` 一样挂在 `bus` 上，
不占 `Agent` 字段。sink 抛异常不影响运行（内部吞掉并 debug 日志）。

#### 9. 人工审批（HITL）：`WAITING_INPUT` 状态机

护栏的 `ToolCallApproval` 命中时，`run` 不会执行该工具，而是：

```python
result = await agent.run(task, settings=settings, user_id="alice", bus=bus)
if result.approval_pending:
    # session.status == WAITING_INPUT，待审批队列在 session.pending_approval
    ...
```

审批/拒绝是**独立入口**（不在 `run` 里）：

```python
from sec.agent import approve, deny

await approve(store, registry, result.session_id, tool_use_id, user_id="alice")
# 或带修改后参数（采纳建议）：arguments={"path": "src/safe.py"}
await deny(store, result.session_id, tool_use_id, user_id="alice")
```

审批后 session 回到 `RUNNING`，再次 `run(session_id=...)` 继续（`approve`/`deny` 只写
`tool_result`，不跑循环）。详见 [[guardrails/api|护栏门面]] 与 [[session]]。

## 关键决策

### 决策 1：Agent 是「名片」，不是「配置对象」

| 方案 | 思路 | 优点 | 代价 |
| --- | --- | --- | --- |
| A. 纯 Protocol | 只约定 run 接口 | 任意实现 | 能力（tools/handoffs）无处体现 |
| B. 配置对象（含运行时字段） | dataclass 持有 tools + model + memory + max_steps | 一次配好、调用短 | 与 `Settings` 抢权威；不可序列化；多 agent 无法共享 |
| **C. 名片（纯声明）+ run 接运行时** | dataclass 只放能写进 YAML 的东西 | ✅ 可比较/可序列化/可复用；权威唯一 | 调用方要显式传 `settings` / `memory` |

**选择 C**。理由见决策 2——旧方案 B 的「一次配好」是假象：`model` 和 `max_steps`
在 `Settings` 里已有一份，`memory` 是共享基础设施。所谓「配好」实际是**配了两份、还要合并**。

### 决策 2：运行时字段不进名片（`model` / `memory` / `max_steps`）

**判据：能写进 YAML 的才是名片。**

| 字段 | 能写进 YAML？ | 判定 |
| --- | --- | --- |
| `name: str` | ✅ | 名片 |
| `instructions: str` | ✅ | 名片 |
| `description: str` | ✅ | 名片 |
| `tools: tuple[Tool, ...]` | ✅（`module:qualname`，`IsolatedExecutor` 已验证可序列化） | 名片 |
| `handoffs: tuple[Agent, ...]` | ✅（嵌套名片） | 名片 |
| `model: ModelProvider` | ❌ 客户端对象 | **`Settings`** |
| `max_steps: int` | ⚠️ 能写，但**已有主** | **`Settings`** |
| `memory: Memory` | ❌ DB 连接池 + Embedder | **`run()`** |

#### 三个字段的具体问题

**① `model` / `max_steps`：和 `Settings` 抢权威**

```python
# config/settings.py（已存在）
provider: str = "openai"
openai_model: str = "gpt-4o-mini"
anthropic_model: str = "claude-sonnet-4-5"
max_steps: int = 10
```

旧设计的三级合并（删掉前的实际文案）：

```python
max_steps=max_steps or self.max_steps,                      # Agent.run 里
max_steps if max_steps is not None else settings.max_steps  # runner 里再来一次
```

**三个来源（参数 / Agent / Settings）合并一个值**——这正是要避免的复杂度。
删掉后只剩 `Settings` 一个来源：

```python
strong = Settings.from_env(openai_model="gpt-5", max_steps=30)
cheap = Settings.from_env(openai_model="gpt-4o-mini", max_steps=5)
await reviewer.run(task, settings=strong)
await summarizer.run(task, settings=cheap)
```

**② `memory`：是基础设施，不是配置**

```python
cognition = Cognition(memory=Memory(embedder, db, provider), knowledge=kb)   # 一个 DB 连接池 + 一个 embedder
```

| 放 Agent 的后果 | 说明 |
| --- | --- |
| 每个 agent 构造一份 | 重复连接池（DB / HTTP 客户端） |
| 或传同一引用 | 那 `Agent` 就不是纯数据：不能进 YAML、不能 `==`、不能 pickle |

多 agent 协作场景（subagent / handoff）尤其明显：**reviewer 和 fixer 要用同一份记忆**，
否则「审查发现的问题」fixer 看不到。

**③ `tools` 为什么反而留下**

`tools` 是可序列化的函数引用（`module:qualname`），且是**「我能做什么」的核心**——
没有它名片就没有意义。需要动态追加时用 `run(extra_tools=...)`（MCP 工具集、按权限过滤）：

```python
await agent.run(task, settings=settings, extra_tools=mcp_tools_for(user_id))
```

`extra_tools` **追加**而非替换——名片声明的是基本功，运行时补的是环境能力。

### 决策 3：handoffs 用独立类型，不是 Tool

| 方案 | 问题 |
| --- | --- |
| A. handoffs 塞进 `tools` | 模型分不清「调工具」与「换人」；`Tool.run()` 无法表达「不返回结果」 |
| B. `Tool(is_handoff=True)` 标记 | 每个工具执行处都要判断标志；类型上无保护 |
| **C. 独立 `Handoff`（无 executor）+ `HandoffRegistry`** | ✅ 类型系统阻止误用；工具路径零改动 |

模型看到的仍是 `transfer_to_<name>`，但它**注册在 `HandoffRegistry`**，loop 里走独立分支（`continue`，不产生 tool_result）。

详见 [[handoff]]。

### 决策 4：tools 用 `Tool`（含 executor），不是 `ToolSpec`

`ToolSpec` 只有 name/description/parameters，没有执行器，无法运行。
Agent 持有 `tuple[Tool, ...]`；`ToolSpec` 是 `T.tool`/`MCP bridge` 的中间产物。

### 决策 5：不引入 `AgentContext`

`runner.run()` 已有 `session_id` / `store` / `bus`，`HookContext.trace_id` 已有
trace 概念——再造一个「运行上下文」就是第三份重复概念。所以**没有** `AgentContext`。

### 决策 6：tools 统一 Tool（函数 / MCP / subagent）

函数、MCP 工具、交接目标都收敛为 [[tool]] 的 ToolSpec，run 时统一注入；MCP 是「工具来源」之一，不是 Agent 的独立能力。

### 决策 7：skills 不作为 Agent 字段

| 方案 | 问题 |
| --- | --- |
| A. `Agent.skills` 字段 | 技能载体是**文件**（SKILL.md），不是对象；声明字段会让「文件与字段」双份状态 |
| **B. 通过 `ProceduralContext.selected_skills` 选择** | ✅ 技能归 procedural（文件 + 渐进加载），Agent 保持纯粹 |

对齐 Claude Code / pi 的做法：技能是「文件资源 + 渐进加载」，不是 Agent 的配置项。

用法见上文「完整样例」的 `procedural_context=ProceduralContext(selected_skills=...)`。

## 参考分析

| 框架 | Agent 设计 | 借鉴点 | 与本设计差异 |
| --- | --- | --- | --- |
| **Claude Code subagent** | frontmatter：`name` / `description` / `tools` / `model`（建议档次）/ 正文 = instructions | **文件即定义**（`~/.claude/agents/*.md`） | 我们不收 `model`：`model: sonnet` 仍需映射到具体 provider/型号，本质是部署配置 |
| **OpenAI Agents SDK** | `Agent(name, instructions, model, tools, handoffs, ...)` | handoffs 作为 tool、Agent 可复用 | 它把 `model` 放 Agent——单进程 demo 友好，多租户下模型选择归部署 |
| **pydantic-ai** | `Agent(model, system_prompt, tools, ...)`，且 `run(model=...)` 可覆盖 | **run 时可覆盖 model** | 它两处都收；我们只留 `settings` 一处 |
| **LangChain** | Agent = Model + Harness（prompt + tools + middleware） | 模型与 harness 分离 | 它是「运行时对象」，我们要求 Agent 是纯声明 |
| **Microsoft Agent Framework** | Agent + 能力（tools / skills / MCP / context） | skills 渐进加载、MCP 工具 | skills 走 procedural（文件型），不是 Agent 字段 |

**结论**：把 `model` 放 Agent 的框架，都是「单进程 + 单部署」假设下的简化。
一旦「同一份 agent 定义服务多租户 / 多模型档位」，模型选择必须上移到部署层——
这正是 `Settings` 的位置。

## 依赖与关系

- 依赖：[[loop]]（执行循环）、[[plan]]（计划数据）、[[base]]（模型）、[[session]]（会话）
- 被调用：[[runner]]（编排）、[[subagent]]（委派）、[[handoff]]（交接）
- 运行时来源：`Settings`（模型 / `max_steps` / 压缩）、`Memory`（记忆门面）、`EventBus`（观测）

## 对应实现

> `src/sec/agent/agent.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 69 | `class Agent` | Agent 名片：我是谁、我能做什么、我能转给谁。不含任何运行时配置。 |

## 相关

- [[运行总览]]
- [[编排总览]]


## `Agent.regenerate()`

```python
result = await agent.regenerate(
    entry_id, settings=settings, session_id=sid, user_id="local"
)
```

**丢弃某条助手回复、从它的 parent 重新生成**（对齐 desktop 的 `retry_message`）。

三个动作：

1. `active_leaf_id` 指回目标的 `parent_id`
2. 重新加载会话（leaf 变了 → `pending_turn_start()` 变成那条 user 消息）
3. `run(resume_turn=True)` —— loop 看到 leaf 上有个没收尾的 turn，**不 append 新 prompt**，
   直接接着生成

**旧回复不删除**：树结构里它只是离开了 leaf 路径，`fork(from_entry_id=旧回复)` 还能找回。

**为什么不用「重发最后一条用户消息」实现**：那会在历史里留下两份相同的提问。

**`runner.run(resume_turn=)` 是显式开关**，不是自动推断 —— 自动推断只看
「末尾是不是 user 消息」会误判正常的 `run(task=...)`。
