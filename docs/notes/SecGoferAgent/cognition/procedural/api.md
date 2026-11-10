---
tags: [cognition, procedural, design, api]
所属模块: src/sec/cognition/procedural/api.py
status: implemented
---

# 程序记忆门面（api）

> 对应源码：`src/sec/cognition/procedural/api.py`（180 行）

## 两个类

```python
class Procedural:
    """行为资源门面：加载（读）+ 维护（写）入口。"""

    def __init__(self, sources=(), *, skills=None, token_budget=4096, estimator=None): ...
    async def load(self, context: ProceduralContext) -> ProceduralSnapshot: ...

class ProceduralStore:
    """装配门面：把 sources + skills + maintainer 组合起来，供 Cognition 持有。"""

    def __init__(self, sources=(), *, skills=None, maintainer=None): ...
    async def load(self, context) -> ProceduralSnapshot: ...
    @property
    def procedural(self) -> Procedural: ...
    @property
    def maintainer(self) -> ProceduralMaintainer | None: ...
    async def maintain(self, session, store, *, context) -> ProceduralMaintenanceResult: ...
```

**`Procedural` = 加载器**，**`ProceduralStore` = 装配（加载器 + 维护器）**。

## `Procedural.load()` —— 每 turn 的核心

```python
async def load(self, context: ProceduralContext) -> ProceduralSnapshot:
    # ① 技能来源的仓库归属校验
    if self._skills is not None:
        self._skills.validate_context(context)

    # ② 算出所有仓库的当前 HEAD → 钉住 revision
    repositories = {}
    for source in self._sources:
        if repo := _source_repository(source, context):
            repositories[str(repo.path)] = repo
    if self._skills and self._skills._repository:
        repositories[str(self._skills._repository.path)] = self._skills._repository
    revisions = [(key, await asyncio.to_thread(lambda r=repo: r.revision)) for key, repo in repositories.items()]
    pinned_context = replace(context, _repository_revisions=tuple(revisions))

    # ③ 加载所有 source（规则 / 偏好）
    blocks = []
    for source in self._sources:
        blocks.extend(await source.load(pinned_context))

    # ④ 技能：元数据全量 + 选中技能正文
    if context.selected_skills and self._skills is None:
        raise ProceduralError("selected skills require a SkillSource")
    if self._skills is not None:
        skill_blocks, skills = await asyncio.to_thread(
            self._skills._load_snapshot,
            tuple(dict.fromkeys(context.selected_skills)),
            skill_revision,
        )
        blocks.extend(skill_blocks)

    # ⑤ 快照 + 预算校验
    snapshot = ProceduralSnapshot(blocks=tuple(blocks), skills=skills)
    if (rendered := snapshot.render()):
        estimated = self._estimator.estimate_tokens([Message.system(rendered)])
        if estimated > self._budget:
            raise ProceduralError(f"procedural context exceeds token budget: {estimated} > {self._budget}")
    return snapshot
```

### 关键点 ②：revision 在 turn 内钉住

**问题**：并发发布时，`UserProfile` 读到 v1、`SkillSource` 读到 v2 → 行为不一致。

**解法**：

```
turn 开始：读所有仓库的 HEAD → revisions 列表
把这个列表写进 context._repository_revisions
所有 source 通过 _load_revision() 读同一个 revision
```

**代价**：每 turn 一次 `git rev-parse`（`asyncio.to_thread`，不阻塞）。

### 关键点 ④：`selected_skills` 的 `dict.fromkeys` 去重

```python
tuple(dict.fromkeys(context.selected_skills))
```

**为什么去重**：调用方可能传 `("a", "a")`；重复加载会重复注入正文。

### 关键点 ⑤：预算超限报错，不截断

```python
if estimated > self._budget:
    raise ProceduralError(f"procedural context exceeds token budget: {estimated} > {self._budget}")
```

| 方案 | 问题 |
| --- | --- |
| A. 超限时截断 | **规则被悄悄丢掉** → 模型不知道「必须双人 review」 |
| **B. 报错** | ✅ 调用方必须减少规则/技能 |

**判据**：规则是**安全约束**，静默丢弃比拒绝运行更危险。

## `ProceduralStore` —— 为什么需要它

`Memory` 需要同时拿到「加载器」和「维护器」：

```python
cognition = Cognition(memory=Memory(...), procedural=ProceduralStore(
    sources=[UserProfile("profiles/USER.md", repo_factory=user_repos)],
    skills=SkillSource(repository=platform_repo),
    maintainer=ProceduralMaintainer(repo, provider, targets, skills=...),
))

# runner 从这里取两者
procedural = memory.procedural.procedural      # 加载器
maintainer = memory.procedural.maintainer      # 维护器
```

| 方案 | 问题 |
| --- | --- |
| A. `Memory(procedural=..., maintainer=...)` 两个参数 | Memory 签名变宽；且维护器是可选组件 |
| **B. `ProceduralStore` 组合** | ✅ Memory 只持一个对象 |

**`maintainer` 可为 None**：只读场景不需要维护器（不写 Git）。

## 关键决策

### 决策 1：`load()` 不缓存

```python
async def load(self, context) -> ProceduralSnapshot:
    """加载（读）：每次读最新文件/仓库 HEAD，不缓存。"""
```

**缓存藏在哪**：

| 层 | 有缓存 |
| --- | --- |
| `SkillSource._catalog` | ✅ mtime 指纹（见 [[cognition/procedural/skills/source]]） |
| `Procedural.load` | ❌ 每 turn 重新组装 |

**为什么不在这一层缓存**：`context` 每次都不同（`selected_skills` / `related_paths`），
缓存键会很复杂。让底层（`SkillSource`）做缓存更精准。

### 决策 2：`token_budget` 默认 4096

```python
Procedural(sources=..., skills=..., token_budget=4096)
```

| 值 | 依据 |
| --- | --- |
| 4096 token | 规则 + 偏好 + 技能正文的合理上限（约占 128k 窗口的 3%） |

**可调**：规则多的企业场景可以调大。

### 决策 3：`estimator` 可注入

```python
Procedural(..., estimator=TokenEstimator())   # 默认 CharCountEstimator
```

**为什么**：估算精度影响「是否超预算」的判断。测试时可以用假的 estimator。

### 决策 4：`ProceduralStore.load` 只是转发

```python
async def load(self, context):
    return await self._procedural.load(context)
```

**没有额外逻辑**——它只是 `Memory` 和 `Procedural` 之间的适配层。

## 参考分析

| 框架 | 行为资源加载 | 借鉴点 | 差异 |
| --- | --- | --- | --- |
| **Claude Code** | `CLAUDE.md` + skills（启动/按需） | 两层加载 | 无 revision 钉住 |
| **pi** | `AGENTS.md` + skills + `/reload` | 手动重载 | 无预算校验 |
| **Cursor** | `.cursorrules` | 项目级 | 无用户级 |
| **sec-main** | `ResourceManager` + `activation` | 原子快照 | 无 token 预算 |

**我们的独有**：turn 内 revision 钉住 + token 预算硬限制。

## 未实现

| 能力 | 状态 |
| --- | --- |
| `ProceduralAPI` / `ProceduralMaintenance`（目标名） | ❌ 当前是 `Procedural` / `ProceduralMaintainer` |
| 规则优先级（项目覆盖平台） | ❌ 都加载，靠 prompt 分组 |
| 技能激活（模型自己选而不是预加载） | 🟡 有 `load_skill` 工具，但 `selected_skills` 是主路径 |

## 对应实现

> `src/sec/cognition/procedural/api.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 36 | `class Procedural` | 行为资源门面；独立预算超限时报错，不截断规则或技能。 |
| 128 | `class ProceduralStore` | 程序记忆统一门面（加载 + 维护），维护可选。 |

## 相关

- [[cognition/procedural/contract]]（`ProceduralContext`）
- [[cognition/procedural/程序记忆总览]]（产出 blocks）
- [[cognition/procedural/contract]]（产出快照）
- [[cognition/procedural/maintenance]]（写方向）
- [[cognition/procedural/skills/source]]（技能来源）
- [[runtime/loop]]（谁调 `load()`）
