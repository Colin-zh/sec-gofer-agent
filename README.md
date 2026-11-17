# sec-gofer-agent

可编程的 AI Agent SDK（从 `sec` 抽取）。提供 Agent 抽象、模型适配、工具生态、
会话与记忆、多 Agent 编排、安全护栏与可观测性等能力。

> 当前处于**骨架搭建阶段（P0）**：目录结构与各模块文件已就位，文件内仅含头部注释说明，尚未实现具体功能。

## 项目结构

```
sec-gofer-agent/
├── src/
│   └── sec/                       # 核心包（src 布局）
│       ├── __init__.py            # 顶层包入口，公共 API 出口
│       ├── py.typed               # PEP 561 类型标记
│       ├── agent/                 # Agent 抽象与主循环
│       │   ├── __init__.py
│       │   ├── agent.py           # Agent 基类/接口
│       │   ├── loop.py            # ReAct 主循环
│       │   ├── planner.py         # 规划策略
│       │   └── runner.py          # 单次运行编排
│       ├── llm/                   # 模型抽象层
│       │   ├── __init__.py
│       │   ├── base.py            # 统一接口基类
│       │   ├── openai_provider.py # OpenAI 适配器
│       │   ├── anthropic_provider.py # Anthropic 适配器
│       │   └── router.py          # 模型路由/fallback
│       ├── messages/              # 消息与上下文
│       │   ├── __init__.py
│       │   ├── message.py         # 消息类型
│       │   └── context.py         # 上下文窗口管理
│       ├── tools/                 # 工具生态
│       │   ├── __init__.py
│       │   ├── tool.py            # 工具抽象
│       │   ├── registry.py        # 工具注册表
│       │   ├── builtin/           # 内置工具
│       │   │   └── __init__.py
│       │   └── mcp/               # MCP 适配（可选依赖）
│       │       └── __init__.py
│       ├── session/               # 会话与状态机
│       │   ├── __init__.py
│       │   ├── session.py         # 会话
│       │   └── state.py           # 状态机
│       ├── memory/                # 记忆系统
│       │   ├── __init__.py
│       │   ├── short_term.py      # 短期记忆
│       │   ├── long_term.py       # 长期记忆（RAG）
│       │   └── working.py         # 工作记忆
│       ├── storage/               # 持久化层（SQLAlchemy）
│       │   ├── __init__.py
│       │   ├── engine.py          # 异步引擎
│       │   ├── models.py          # ORM 模型
│       │   ├── session_store.py   # 会话存储
│       │   └── checkpoint_store.py # 检查点存储
│       ├── orchestration/         # 多 Agent 编排
│       │   ├── __init__.py
│       │   ├── subagent.py        # 子 Agent 委托
│       │   ├── workflow.py        # 工作流/DAG
│       │   └── handoff.py         # Agent 交接
│       ├── guardrails/            # 安全护栏
│       │   ├── __init__.py
│       │   ├── input_filter.py    # 输入过滤
│       │   ├── output_filter.py   # 输出过滤
│       │   └── policy.py          # 审批策略（HITL）
│       ├── observability/         # 可观测性
│       │   ├── __init__.py
│       │   ├── tracing.py         # 调用链追踪
│       │   ├── metrics.py         # 指标统计
│       │   └── logging.py         # 结构化日志
│       ├── config/                # 配置管理
│       │   ├── __init__.py
│       │   └── settings.py
│       ├── exceptions/            # 异常体系
│       │   ├── __init__.py
│       │   └── errors.py
│       └── utils/                 # 内部工具函数
│           └── __init__.py
├── tests/                         # 测试（unit / integration / e2e）
├── tutorial/                      # 教程（01-15）+ 可运行示例（demos/）
├── docs/
│   └── notes/SecGoferAgent/       # Obsidian 设计文档 vault
├── .github/workflows/             # CI/CD
│   ├── ci.yml                     # lint + typecheck + test
│   └── release.yml                # 发布到 PyPI
├── pyproject.toml                 # 依赖 / 构建 / 工具配置
├── README.md
├── .gitignore
└── .python-version
```

## 架构分层

| 层次 | 目录 |
| --- | --- |
| 核心抽象 | `agent/`、`messages/` |
| 执行与编排 | `agent/loop.py`、`orchestration/` |
| 工具生态 | `tools/` |
| 状态与持久化 | `session/`、`memory/`、`storage/` |
| 可观测性与安全 | `observability/`、`guardrails/` |
| 集成与扩展 | `config/`、`tools/mcp/`、`llm/router.py` |
| 运行时能力 | `llm/`、`utils/` |

## 开发

> **`tests/` 是本地资产**（`.gitignore` 忽略，不进版本库）。CI 只跑
> ruff / pyright / 文档一致性 / 导包卫生 6 项检查；**测试在本地跑**：
>
> ```bash
> make test        # 622 个用例
> make check       # 全部门禁
> ```

### 约定

- **导入规范**：import 默认放模块头部；循环依赖优先通过职责拆分 / 共享协议模块 / 调整依赖方向解决。
  两种情况**允许**：
  - `if TYPE_CHECKING:` 里只放类型标注用的 import（运行时零开销）
  - 函数内延迟 import（唯一目的：打断顶层环，例：`cognition/procedural/api.py` 延迟取 `runtime.context.CharCountEstimator`）

  这两类边都不算真依赖——`scripts/check_deps.py` 只检查**模块顶层** import。
- **质量工具**：`ruff`（lint + 格式化）+ `pyright`（类型检查）+ `pytest`（测试）+ `scripts/check_{docs,deps}.py`。CI 跑 ruff / pyright / 文档一致性 / 导包卫生；**pytest 只在本地跑**（`tests/` 不进版本库）
- **类型标注**：SDK 对外 API 必须提供类型注解（`py.typed`），作为下游使用者的接口契约
- **设计文档**：`docs/notes/SecGoferAgent/`（Obsidian vault），与 `src/sec/` 同结构，详见 `通用Agent SDK架构.md`
- **文档先行**：先编写或更新对应 Python 模块的详细设计文档（职责、接口、依赖、关键决策、错误处理和验证边界），与项目维护者确认后再实现。新增模块同时补齐同名设计文档与总览导航；实现后回填实际接口、完成状态及未实现边界，不能将设计目标标记为已实现。包入口以模块总览记录公共导出。
- **详细设计写法**：一篇文档是对应 Python 模块的整体说明，面向新人解释职责、核心抽象、调用关系与关键决策，不使用开发阶段编号或阶段计划组织正文。已实现行为与未确认提案明确区分；每项新决策说明背景、候选方案的优缺点及倾向，必须经维护者确认，不能将作者倾向写成既定选择。框架参考注明来源和可借鉴边界，不直接照搬其术语或基础设施。
- **原有详设保护与决策维护**：保留原有详设风格、有效章节、示例及关键取舍，不无关重写。新内容归入职责、核心抽象、关键决策等对应位置，不在文末堆叠补充章节。决策确认或实现后及时更新状态，合并重复说明、清理已撤回和过时提案，保留选择理由及实际边界，不坚持 append-only；真正未定的内容才标“待确认”，暂缓项不作为当前实现前提。超出已授权范围的原文修订先取得维护者确认。总设计归入模块总览，内部导航使用 Obsidian 双链，不引用本地图片链接。
- **决策单一来源**：跨模块变动的目的、核心选择、实现范围和验收条件集中于所属模块总览；配合模块只维护实际职责、接口与约束并引用核心设计，不重复方案比较或另设同一架构决策。一个决策只维护一处。

## 快速开始

```bash
uv sync --group dev   # 安装运行时依赖 + 开发工具
uv run ruff check .   # 代码检查
uv run pyright        # 类型检查
make test             # 运行测试（622 个用例，tests/ 是本地资产）
```
