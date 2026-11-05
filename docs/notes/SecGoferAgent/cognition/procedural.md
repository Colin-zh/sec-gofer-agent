---
tags: [memory, design]
所属模块: src/sec/cognition/procedural.py
---

# 程序性记忆设计（Procedural）

> 对应源码：`src/sec/cognition/procedural.py`。文件来源、规则加载、技能目录发现/显式选择、资源读取、受授权的三类资源维护和版本管理已实现；自动技能学习及运行时自主选择后置。
>
> **已重构**：合并 [[procedural]] 到本文件（一个记忆层一个脚本，对齐 semantic/episodic）；维护精简 6 项（去 jsonschema、managed region 改 bullet 列表、evidence 改 entry_id 引用、skill 标题可选、敏感检测精简、去 fingerprint）。

## 职责（先看这个）

**Procedural = 被采纳的行为规则与方法（行为资源层）**：管理用户明确要求长期遵循的偏好、执行规则和任务技能，而不是第三种向量记忆库。

| 部分 | 内容 | 存储 |
| --- | --- | --- |
| 隐式 | 模型权重中的技能（reasoning/语言能力） | ❌ 不存储（模型本身） |
| 显式 | 用户长期偏好、Execution Rules、Skills | 文件资源 + 加载/选择 |

本模块只管理显式部分；模型权重中的能力不由本模块存储或更新。

## 统一门面（ProceduralStore）

**ProceduralStore = 程序记忆的统一门面**，组合「加载（Procedural）+ 维护（ProceduralMaintainer）」，维护可选：

```python
store = ProceduralStore(
    sources=[
        UserProfile("profiles/USER.md", user_id="alice", repository=repo),
        ExecutionRules("rules/exec.md", workspace=ws),
    ],
    skills=SkillSource(repository=repo),
    # 维护三件套（可选，一起传才启用，缺一报错）：
    repository=repo,
    provider=provider,
    targets=[ProceduralTarget("preferences", "user_preference", "profiles/USER.md")],
)

snapshot = await store.load(context)                             # 读：加载 → snapshot → render
result = await store.maintain(session, store_, context=context)  # 写：提取 → 发布 → 进度
```

- **加载（必选）**：`sources` + `skills`，`load(context)` → `ProceduralSnapshot.render()` 注入 system 上下文。
- **维护（可选）**：`repository` + `provider` + `targets` 三件套一起传才启用；只加载时三者都省略，`maintain` 报错。
- **组合不重写**：ProceduralStore 内部组合 `Procedural`（读）+ `ProceduralMaintainer`（写），不重写逻辑。

## 资源分类与加载策略

| 类别 | 内容 | 推荐载体 | 加载策略 |
| --- | --- | --- | --- |
| User Preferences | 用户明确要求长期遵循的语言、表达与协作偏好 | USER.md 等用户偏好文件 | 当前用户范围内常驻加载，不按 query 检索 |
| Execution Rules | 项目执行约定，如测试要求、修改前检查、审批要求 | 工作区规则文件或开发者配置 | 按工作区、相关路径等适用范围加载 |
| Skills | 特定任务的方法、步骤、前置条件与失败处理 | 技能目录：说明文件 + 可选脚本/模板 | 发现名称、描述、适用条件，选中后加载正文 |

**文件存储统一，不代表全部正文都常驻注入。** 常驻规则应精简、持续可见；技能正文按任务选择，避免上下文膨胀。本阶段显式配置文件路径和技能元数据，不扫描默认目录或解析特定 frontmatter；USER.md / RULES.md / SKILL.md 是示例命名，不是强制约定。

## 核心抽象（第一阶段已实现）

顶层抽象是「资源来源 + 统一门面」，不是向量仓库：

```text
ProceduralStore（统一门面，加载 + 维护）
├─ 加载（Procedural）
│   ├─ UserProfile         → 加载当前用户的长期偏好
│   ├─ ExecutionRules      → 加载当前工作区、相关路径适用的规则
│   └─ SkillSource
│      ├─ discover → 获取技能名称、描述、适用条件
│      └─ load     → 加载选中技能的正文
└─ 维护（ProceduralMaintainer，可选）
    └─ targets → 提取 → 校验 → RepoStore.publish → 进度确认

store.load(context) → ProceduralSnapshot → ContextManager.assemble → system 上下文
store.maintain(session, store, context) → 提取变更 → Git 发布 → 进度确认
```

ProceduralContext 包含 user_id、workspace、related_paths 和 selected_skills。用户、工作区与相关路径用于选择适用规则；技能通过 selected_skills 名称显式选择。本阶段不根据任务文本自动选择技能。

ProceduralBlock 包含 name、content、category、source 和 content_hash；category 为 user_preference / execution_rule / skill。来源负责范围过滤，块保留完整正文、解析后的来源路径及 SHA-256 内容版本。Skill 描述包含 name、description、path 和 when_to_use。

来源负责发现/加载资源；上下文组装负责呈现，不要求所有来源支持 search、embedding 或 top-k。

### 公共接口与使用示例

```python
from pathlib import Path

from sec import Settings, ToolRegistry, run
from sec.memory import (
    ExecutionRules, Procedural, ProceduralContext,
    Skill, SkillSource, UserProfile,
)

workspace = Path("/path/to/project")
skills = SkillSource([
    Skill(
        name="release",
        description="发布服务：测试、部署、回滚",
        path=workspace / "skills/release/SKILL.md",
        when_to_use="执行服务发布时",
    ),
])
procedural = Procedural(
    sources=[
        UserProfile("/path/to/alice/USER.md", user_id="alice"),
        ExecutionRules(workspace / "RULES.md", workspace=workspace),
        ExecutionRules(
            workspace / "src/RULES.md",
            workspace=workspace,
            applies_to=("src",),
        ),
    ],
    skills=skills,
    token_budget=4096,
)
context = ProceduralContext(
    user_id="alice",
    workspace=workspace,
    related_paths=(Path("src/service.py"),),
    selected_skills=("release",),
)

catalog = skills.discover()             # 仅元数据，不读取所有技能正文
method = await skills.load("release")   # 直接按名称加载完整正文
snapshot = await procedural.load(context)

result = await run(
    Settings.from_env(), ToolRegistry(), "你是项目助手", "发布服务",
    procedural=procedural,
    procedural_context=context,
)
```

- UserProfile 的 user_id 可选；设置后只加载匹配用户的文件。未绑定时，由调用方保证每次运行配置的是正确用户的文件。
- ExecutionRules 不设 workspace 表示全局适用的调用方执行约定；设 workspace 后要求运行提供工作区，只对该工作区及其子目录生效。
- applies_to 是工作区内的路径子树前缀，不是 glob。related_paths 的相对路径以运行 workspace 为基准；没有匹配的相关路径时，不加载该路径规则。配置前缀越出工作区（含 symlink）时报错。
- SkillSource 要求技能名唯一；重复选择同一名称只加载一次。未知技能或空技能正文明确报错。
- 不配置 Procedural 时保持原运行行为；配置 procedural_context 却未提供 Procedural 时拒绝运行，避免忽略配置。

### 受管版本与自动维护接线

普通文件配置继续只读使用；需要自动维护时显式配置专用仓库，读取端与维护端引用同一个 repository：

```python
from sec.memory import (
    ProceduralMaintainer, ProceduralTarget,
)
from sec.storage.repo_store import RepoStore

repository = RepoStore(
    "/path/to/alice-memory.git", scope="alice", initialize=True,
)
skills = SkillSource(
    directories=["/path/to/downloaded-skills"],
    repository=repository,
    repository_prefix="skills",
)
procedural = Procedural(
    sources=[
        UserProfile("profiles/USER.md", user_id="alice", repository=repository),
        ExecutionRules(
            "rules/project.md", workspace=workspace, repository=repository,
        ),
    ],
    skills=skills,
)
maintainer = ProceduralMaintainer(repository, provider, [
    ProceduralTarget("preferences", "user_preference", "profiles/USER.md"),
    ProceduralTarget("project", "execution_rule", "rules/project.md", workspace),
    ProceduralTarget("methods", "skill", "skills"),
], skills=skills)
result = await run(
    Settings.from_env(), ToolRegistry(), "你是助手", "以后默认简短回答",
    provider=provider,
    procedural=procedural,
    procedural_context=ProceduralContext(user_id="alice", workspace=workspace),
    procedural_maintainer=maintainer,
    procedural_maintenance_threshold=1,
)
reports = result.procedural_maintenance
```

仓库内尚不存在的受管偏好/规则是空资源；已经配置的普通磁盘文件缺失仍然报错，不混淆两种读取契约。一次 `Procedural.load` 对同一仓库先固定 HEAD revision，再从该 revision 读取偏好、规则、技能目录和所选正文，避免并发发布时混合版本。initialize 仅用于显式初始化/打开专用仓库，不能将当前项目目录转换为记忆仓库。宿主负责持久保存仓库路径和 SessionStore；示例不自动创建下载目录或访问网络。

不传自动阈值不触发维护。需要主动处理完整来源时，使用 `await maintainer.maintain(session, store, context=context)`；无需检索模型、embedding 或 Semantic Memory。详细报告和恢复契约见 [[procedural]]、[[repo_store]]。

## 关键设计决策

### 决策 1：按内容作用分类，不按静态/动态来源分类

**静态/动态是录入和更新方式；Semantic/Procedural 是内容作用。**

| 维度 | Semantic | Procedural |
| --- | --- | --- |
| 内容作用 | 提供事实、认识，帮助判断「是什么」 | 提供已采纳的规则、方法，指导「怎么做」 |
| 静态来源 | [[knowledge]]：人工导入的知识资料 | 人工配置的偏好、执行规则、技能 |
| 动态来源 | [[semantic]]：从对话沉淀的事实、偏好 | 经确认的长期行为规则、用户要求保存/修改的自有方法 |

边界示例：

- 「用户喜欢简短回复」是 Semantic 偏好；「今后请默认简短回复」是用户明确采纳的 Procedural 规则。
- 查询「发布手册规定了什么」时，手册是 Knowledge 资料；执行发布时采纳其中的方法，该方法发挥 Procedural 作用。
- 文档含有操作步骤，不代表自动归属 Procedural；外部资料和模型推断不能自动提升为行为指令。

同一来源可以承担资料与方法两种用途，不要求复制到两个库；采用方法时可保留来源引用。

### 决策 2：规则常驻加载，技能按需选择

- 用户长期偏好不受 [[gate]] 的事实记忆检索决策控制，即使当前输入是问候或普通问答，也应加载适用规则。
- Execution Rules 按配置的工作区、路径等条件选择，不以文本相似度决定是否适用。
- Skills 先发现目录信息，再显式指定并加载正文；按需选择不等于必须向量检索。由 Agent 在运行中选择/加载技能的工具接口后置，当前目录信息本身不授权加载或执行。
- 不新增「只有操作类问题才检索 Procedural」的默认门控。

每个外层 turn 开始时重新加载文件，以反映文件修改；该 turn 的内层模型/工具循环复用同一快照。续跑时重新加载，规则与技能正文不写入 session 树，也不进入历史压缩摘要。

独立预算默认 4096 token，使用 CharCountEstimator 启发式估算，也可传入 TokenEstimator。预算包含规则、选中技能正文、技能目录元数据及呈现文本；超过预算抛出 ProceduralError，不截断正文。组装后的完整 system 上下文仍参与 ContextManager 的总窗口压力评估。

### 决策 3：文件为权威来源，索引仅为可选辅助

- 文件可阅读、可编辑，保留完整步骤和技能资源结构。
- 项目规则与技能可随 Git 管理；个人偏好是否纳入 Git 单独配置。
- 不复用 [[knowledge]] 的 chunk ingestion 作为默认录入方式，不要求 Procedural 必须有数据库表。
- 技能规模扩大后可以建立关键词或向量索引，但索引只负责找到技能；文件负责提供完整、当前有效的内容。

### 决策 4：行为上下文不等于授权

- 常驻规则在上下文组装阶段单独呈现，不与事实性证据混为一谈。loop 只负责每轮加载快照，ContextManager.assemble(procedural=snapshot) 统一渲染并附加到基础 system prompt，再经过原有 context / before_provider_request hooks；不改变模型消息角色，也不新增事实 EvidenceRef。
- 用户偏好不能覆盖框架安全约束或开发者强制规则；本次明确要求可以覆盖非强制的长期默认偏好。
- 本阶段 ExecutionRules 仅接收调用方明确配置的可信执行约定，作为必须遵循的规则呈现，但不能覆盖基础 system 约束。没有任意外部文件自动发现或信任级别提升；多级规则冲突裁决后置，不依赖文件名称决定权限。
- 加载 Skill 只提供方法，不授权脚本运行或工具调用；执行仍经过工具与审批机制。
- 文件来源应可追溯；已配置且适用的文件缺失、读取失败或编码错误抛出 ProceduralError，不伪装成成功加载。空规则文件视为无规则，未配置来源则不加载；错误通过 runner 标记会话 FAILED 并向调用方抛出。内容 hash 出现在当前请求中，但尚未形成持久化审计日志。

### 决策 5：加载与写入整理分离

加载与维护已实现；三类资源维护、专用本地 Git 版本与外挂技能包的核心设计统一见 [[记忆总览#Procedural 维护、版本与外挂技能包（已实现）]]。UserProfile、ExecutionRules 和 SkillSource 继续承担读取职责，不在 load 内提取或写文件；独立维护流程按授权更新偏好、执行规则和自有技能，外挂包只读。

### 决策 6：运行中技能加载（已实现）

**背景**：显式选中技能后形成快照，任务推进中才发现所需技能时，需要决定是否允许更新。

| 方案 | 优点 | 代价 | 采用 |
| --- | --- | --- | --- |
| 仅运行入口选择 | 快照稳定 | 中途发现技能需重新运行 | ❌ |
| **只读 `load_skill(name)` 工具** | 可按任务需要加载 | 需注册范围、去重与预算校验 | ✅ |
| 任意文件读取作为技能 | 灵活 | 来源和权限不可控 | ❌ |

**实现**：`make_skill_tool(procedural.skills, allowed=...)`（在 [[tool]] 的 `tools/builtins`）。

模型看到 `## Available skills`（name + description + when_to_use）→ 判断需要 →
调 `load_skill(skill_name="code-review")` → 拿到正文写进对话。

**边界**：
- 只加载已注册目录/仓库内的文件（`_checked_path` 校验，拒绝越界与 `..`）
- `allowed` 白名单按用户授权限定；名单外的技能连名字都不出现在「可加载」清单
- 失败返回**文本**（可加载清单），不抛异常——让模型自纠，不中断 run
- 加载**不授权**脚本执行或绕过审批（见决策 4）

`selected_skills` 保留为确定性覆盖：命令式触发（`/review`）、短技能必用、权限限定。

### 决策 7：目录指纹缓存 + 正文剥 frontmatter（性能与 token）

`Procedural.load()` **每 turn 调用一次**，技能目录若每 turn 全量扫描就是纯开销。

#### ① mtime 指纹缓存

```python
key = (self._stamp(), revision)   # 目录 mtime_ns + 每个 SKILL.md 的 (mtime_ns, size)
if cached and cached[0] == key:
    return cached[1], cached[2]    # 命中：≈1ms
...                                # 未命中（有变化）：全量扫描 ≈13ms
```

| 场景 | 优化前 | 优化后 |
| --- | --- | --- |
| 无变化（绝大多数 turn） | 16 ms/turn | **1.2 ms/turn** |
| 新增 / 修改 / 删除技能 | 16 ms/turn | 16 ms（仅一次） |
| 自动热更新 | ✅ | ✅ **保持** |

**实测（100 个技能，10 turn）**：160 ms → 12 ms，**13x**。

实现要点：
- `os.scandir` 的 `DirEntry` 自带类型缓存（比 `iterdir + is_dir + is_symlink` 快约 2 倍）
- 遍历顺序与 `_directory_skills()` 一致（否则指纹不变但内容变了）
- `threading.Lock` 保护，`_stamp()` 在锁外算（不长时间持锁）
- 目录消失 → 指纹变哨兵值 → 缓存失效 → 错误正确传播（不返回旧结果）

**参考项目都放弃自动热更新换性能**：

| | 缓存 | 刷新 |
| --- | --- | --- |
| pi | 启动扫一次 | `/reload` 手动 |
| sleuth | 进程级 `_SKILLS` | `refresh_skills(force=True)` 启动时 |
| sec-main | `_available_snapshot` | `resources.reload()` 初始化时 |

我们保留自动热更新，另提供 `SkillSource.refresh()` 兜底
（网络盘 / 容器挂载 / 粗粒度时间戳这类 mtime 不可靠的场景）。

#### ② 正文剥 frontmatter

元数据（`name` / `description` / `when_to_use`）已单独解析并渲染，
正文再带一遍 frontmatter 就是**重复信息 + token 浪费**（≈50–100 token/技能）。

```python
ProceduralBlock(content=_strip_frontmatter(全文),   # 只留正文
                content_hash=sha256(全文))          # 版本标识仍覆盖 frontmatter
```

**只对 `category == "skill"` 剥**：`USER.md` / `rules/*.md` 可能带自定义头部
（如 `<!-- sec:managed:start -->` 维护标记），原样保留。

对齐 pi（`stripFrontmatter`）、sleuth（`parse_file`）、sec-main（`_frontmatter`）。

### 决策 8：资源归属按「类型」分，一个 Agent 服务多用户（F2）

服务化部署时不能「每用户一个 Agent」——`RepoStore(scope=user_id)` 一旦绑定用户，
Agent 就不可复用。而**不同类型资源的归属不同**：

| 资源 | 谁维护 | 隔离维度 | 载体 |
| --- | --- | --- | --- |
| **Skills**（技能市场） | 平台 | 无（共享） | `PLATFORM_SCOPE` 仓库 |
| **ExecutionRules**（公司制度） | 平台 / 项目 | `workspace` + `applies_to` | 平台仓库（或项目仓库） |
| **UserProfile**（USER.md） | 用户自己 | `user_id` | 用户仓库（`ScopedRepoStore`） |

#### ① 平台级放行：`PLATFORM_SCOPE`

```python
PLATFORM_SCOPE = "platform"

def _validate_repository_scope(repository, context):
    if repository is None or repository.scope == PLATFORM_SCOPE:
        return                                    # ← 平台级：任何人可读
    if context.user_id != repository.scope:
        raise ProceduralError("procedural repository scope does not match the run user")
```

不放行就得把每个共享技能复制到每个用户仓库——技能市场不成立。

#### ② 用户级分流：`ScopedRepoStore`（LRU）

```python
user_repos = ScopedRepoStore("/data/users", max_cached=128)
store = ProceduralStore(
    sources=[UserProfile("profiles/USER.md", repo_factory=user_repos)],
    skills=SkillSource(repository=platform_repo),      # 平台固定
)
```

`RepoStore.__init__` 有开销（`os.walk` + git 命令 + snapshot），不能每请求重建；
但永久缓存会随用户数增长，所以 LRU + 上限。**淘汰只丢内存引用**，Git 文件仍在磁盘。

`ScopedRepoStore.__call__` 即 `for_user`，可直接当 `repo_factory` 传。

**路径安全**：`user_id` 要拼进磁盘路径，拒绝 `/`、`\\`、`.`、`..`
（`_safe_user_segment`），否则 `user_id="../.."` 会逃出 base。

#### ③ `repo_factory`：构造时不知道用户，`load` 时解析

```python
class _RepositoryResolver:
    def repository_for(self, context: ProceduralContext) -> RepoStore | None:
        if self._repo_factory is None:
            return self._repository                 # 固定（平台 / 单用户）
        if not context.user_id:
            raise ProceduralError("repo_factory requires a nonempty run user_id")
        return self._repo_factory(context.user_id)  # 每用户
```

`UserProfile` / `ExecutionRules` 继承它；`repository=` 与 `repo_factory=` 互斥。

#### ④ 一次请求的数据来源

```
alice 请求（同一个 Agent 实例）
  ├─ UserProfile（用户级）  → /data/users/alice/profiles/USER.md
  ├─ ExecutionRules global（平台级）→ /data/platform/rules/global.md
  ├─ Skills（平台级）        → /data/platform/skills/code-review/SKILL.md
  ├─ semantic / episodic     → vector_store WHERE scope = 'alice'
  └─ knowledge               → vector_store WHERE scope IN ('public', 'alice')
```

`bob` 用同一份 `ProceduralStore`，只换 `ProceduralContext(user_id="bob")`。

**测试**：`tests/test_procedural_multiuser.py`（24 个，含 LRU 淘汰、路径穿越、双用户隔离）。

### 决策 9：规则与技能维护的采纳流程（已实现）

**背景**：观察到的成功方法不自动成为长期规则，模型自称成功不足以验证技能；人工文件不能被自动覆盖。

| 方案 | 优点 | 代价 |
| --- | --- | --- |
| 用户手工维护文件 | 权威来源清楚 | 更新成本由用户承担 |
| 生成草稿，确认后写受管文件 | 保留采纳控制 | 需要确认与冲突处理 |
| 模型直接写长期文件 | 自动化高 | 未验证内容可能改变行为 |

三类资源的采用条件、授权范围和进度统一归入总览，不在此重复架构选择。用户明确的长期要求可在启用的范围内更新偏好或项目规则；用户明确要求保存/修改/删除的方法可维护为自有技能，验证状态必须有依据。系统自主归纳并自动发布技能不在本轮范围，不与用户要求保存方法、外挂包只读注册混为一谈。

SkillSource 已支持本地目录发现、SKILL.md 元数据解析及受限包资源定位，复用 Skill 与已有快照预算。Git 发布和来源进度的恢复规则见总览与对应模块文档。

## 迁移与后续范围

- 已替换未接入运行流程的 ProceduralStore / ProceduralHit / ProceduralType 原型及对应公共导出。调用方使用 Procedural、UserProfile、ExecutionRules、SkillSource 等文件 API；ProceduralBlock 也改为文件快照结构，不再有 type/scope 向量字段。
- 已移除旧向量方案的 ORM 定义；Procedural 使用文件资源，不创建 procedural 数据库表。项目处于开发阶段，不提供旧向量数据迁移或兼容层。
- 规则/技能不接入 [[api]] 的事实证据流；未来若需要 EvidenceRef 或持久化审计，单独设计。
- 三类资源的授权维护、版本发布与本地外挂包发现/使用已实现。自主技能学习、多级规则冲突裁决、规模化索引和运行时自主选择技能工具仍后置。

## 相关

- [[记忆总览]]（Procedural 定位）
- [[semantic]]（事实/偏好与行为规则的边界）
- [[knowledge]]（资料来源，不自动成为行为指令）
- [[context]]（上下文组装与预算）
- [[gate]]（事实检索门控，不控制常驻规则加载）
