---
tags: [cognition, procedural, design, sources]
所属模块: src/sec/cognition/procedural/sources.py
status: implemented
---

# 行为资源来源（sources）

> 对应源码：`src/sec/cognition/procedural/sources.py`（266 行）

## 职责

两类 source（用户偏好 / 执行规则）+ 仓库解析（固定 vs 按用户）。

```python
UserProfile("profiles/USER.md", repo_factory=user_repos)   # 用户级
ExecutionRules("rules/global.md", repository=platform_repo) # 平台级
ExecutionRules("rules/payment.md", repository=platform_repo,
               workspace=Path("/repo"), applies_to=("src/payment",))  # 项目级
```

## 8 个成员

| 名称 | 类型 | 职责 |
| --- | --- | --- |
| `_RepositoryResolver` | mixin | 固定仓库 vs `repo_factory` 二选一 |
| `_source_repository` | 函数 | 鸭子类型探测 source 的仓库 |
| `_repository_revision` / `_load_revision` | 函数 | 取 turn 内钉住的 revision |
| `_safe_user_segment` | 函数 | 防目录穿越（`user_id` 拼路径） |
| `ScopedRepoStore` | 类 | 按 `user_id` 路由到用户仓库（LRU） |
| `UserProfile` | 类 | `USER.md`（用户偏好） |
| `ExecutionRules` | 类 | `rules/*.md`（执行规则，可按 workspace 匹配） |

## 两类 source 的差异

| | `UserProfile` | `ExecutionRules` |
| --- | --- | --- |
| category | `user_preference` | `execution_rule` |
| 隔离维度 | **`user_id`** | `workspace` + `applies_to` |
| 谁能改 | 用户自己 | 平台 / 项目维护者 |
| 匹配逻辑 | `context.user_id == self._user_id` | 见下 |

### `ExecutionRules.applies()` —— 三级匹配

```python
def applies(self, context) -> bool:
    validate_repository_scope(self.repository_for(context), context)   # ① 仓库归属
    if self._workspace is None:
        return True                      # 无 workspace 限制 → 全局规则
    if context.workspace is None:
        raise ProceduralError("workspace-scoped execution rules require a run workspace")
    workspace = context.workspace.resolve()
    if not workspace.is_relative_to(self._workspace):
        return False                     # ② workspace 不匹配
    if not self._applies_to:
        return True                      # 无路径限制 → 项目级全局
    paths = tuple((workspace / p).resolve() for p in context.related_paths)
    return any(p.is_relative_to(root) for p in paths for root in self._applies_to)  # ③ 路径匹配
```

**三级**：仓库归属 → workspace → `related_paths`。

**为什么要三级**：规则库可以同时服务多个项目，「支付模块必须双人 review」只对
`src/payment/**` 生效。

## `repo_factory` —— 构造时不知道用户

```python
UserProfile("profiles/USER.md", repo_factory=user_repos)
# 构造时：只记 path（相对）+ factory
# load 时：repository_for(context) → factory(context.user_id) → 该用户的仓库
```

**为什么需要**：多用户部署下，一个 `UserProfile` 实例要服务所有用户。
构造时无法知道「这次是哪个用户」。

| 配置 | `repository_for(context)` 返回 |
| --- | --- |
| `repository=platform_repo` | 固定仓库（平台共享） |
| `repo_factory=user_repos` | `user_repos(context.user_id)`（每用户） |
| 都没传 | `None`（文件系统路径） |

**互斥校验**：同时传 `repository` 和 `repo_factory` → 构造时报错。

## `ScopedRepoStore` —— 用户仓库的 LRU 缓存

```python
user_repos = ScopedRepoStore("/data/users", max_cached=128)
repo = user_repos.for_user("alice")          # 首次创建 + initialize=True
repo = user_repos("alice")                   # __call__ 等价（可直接当 factory）
user_repos.cached                            # 当前缓存条目数
```

### 为什么需要 LRU

| 事实 | 影响 |
| --- | --- |
| `RepoStore.__init__` 有开销（`os.walk` + git 命令 + snapshot） | 不能每请求重建 |
| 用户多了以后永久缓存会涨 | 需要上限 |
| 每个 `RepoStore` ~几 KB | 128 个 ≈ 几百 KB（可接受） |

**淘汰语义**：只丢**内存引用**，Git 文件仍在磁盘；下次用到重新构造
（`_validate_repository` 会校验 `owner.json`）。

### 双检锁 —— 锁外构造

```python
def for_user(self, user_id: str) -> RepoStore:
    segment = _safe_user_segment(user_id)
    with self._lock:
        if cached := self._cache.get(segment):
            self._cache.move_to_end(segment)      # LRU 刷新
            return cached
    # 锁外构造（慢：os.walk + git）
    repository = RepoStore(self._base / segment, scope=user_id, initialize=True)
    with self._lock:
        if existing := self._cache.get(segment):  # 并发首访问：别人可能先建好
            return existing
        self._cache[segment] = repository
        if len(self._cache) > self._max:
            self._cache.popitem(last=False)
        return repository
```

**为什么锁外构造**：`RepoStore.__init__` 几十毫秒，持锁会阻塞所有其他用户。

**代价**：并发首访问同一用户会构造两次（浪费但正确）。

## `_safe_user_segment` —— 防目录穿越

```python
def _safe_user_segment(user_id: str) -> str:
    segment = user_id.strip()
    if (not segment or segment in {".", ".."}
        or "/" in segment or "\\" in segment
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in segment)):
        raise ProceduralError(f"invalid user id for repository path: {user_id!r}")
    return segment
```

**为什么必须**：`user_id` 会被拼进磁盘路径（`/data/users/<user_id>`）。
没有校验的话 `user_id="../.."` 会逃出 `base_path`，读写任意位置。

**四个校验**：

| 检查 | 拦什么 |
| --- | --- |
| 空 / `.` / `..` | 相对路径穿越 |
| `/` / `\` | 多级路径 |
| 控制字符（`\x00`–`\x1f`, `\x7f`） | OS 层面的路径截断 |

## `_validator_repository_scope` 的放行

`validate_repository_scope` 在 [[block]] 里（共享）：

```python
if repository is None or repository.scope == PLATFORM_SCOPE:
    return                    # 平台级：任何人可读
if context.user_id != repository.scope:
    raise ProceduralError("scope does not match the run user")
```

**为什么在 `block.py`**：`skills` 也要用它，放这里会循环（见 [[block]]）。

## 关键决策

### 决策 1：`UserProfile` 用 `user_id`，`ExecutionRules` 用 `workspace`

| 资源 | 谁维护 | 隔离维度 | 理由 |
| --- | --- | --- | --- |
| 用户偏好 | 用户自己 | `user_id` | 「我的偏好」天然是按人的 |
| 执行规则 | 平台 / 项目 | `workspace` + `applies_to` | 「支付模块要双人 review」是按项目的 |

**不是「全部跟用户」**：技能和执行规则是平台资产，跟用户走会导致「每个用户一份技能市场」。

### 决策 2：用 `_RepositoryResolver` mixin 而不是复制代码

`UserProfile` 和 `ExecutionRules` 的仓库解析逻辑完全相同（固定 vs factory）。
抽成 mixin：

```python
class _RepositoryResolver:
    def repository_for(self, context) -> RepoStore | None:
        if self._repo_factory is None:
            return self._repository
        if not context.user_id:
            raise ProceduralError("repo_factory requires a nonempty run user_id")
        return self._repo_factory(context.user_id)
```

**为什么是 mixin 而不是基类**：两个类的其他字段完全不同（一个是 profile，
一个是 rules），只有仓库解析这一小块共享。

### 决策 3：`_source_repository` 用鸭子类型探测

```python
def _source_repository(source: object, context) -> RepoStore | None:
    """解析任意 source 的仓库；不支持仓库的来源返回 None。"""
    resolver = getattr(source, "repository_for", None)
    if not callable(resolver):
        return None
    return resolver(context) if isinstance(resolver(context), RepoStore) else None
```

**为什么不用 Protocol**：`ProceduralSource` 是公开协议，加 `repository_for` 会
破坏第三方实现（他们只想实现 `load`）。

## 参考分析

| 框架 | 用户/项目级配置 | 借鉴点 | 差异 |
| --- | --- | --- | --- |
| **Claude Code** | `CLAUDE.md`（项目）+ `~/.claude/CLAUDE.md`（用户） | 层级配置 | 无 Git 仓库版本化 |
| **pi** | `AGENTS.md` + skill 目录 | 文件驱动 | 无租户隔离 |
| **Cursor** | `.cursorrules`（项目） | 项目级规则 | 无用户级 |
| **sleuth** | `.sleuth/skill(s)` + 全局目录 | 多来源合并 | 无 workspace 路径匹配 |

**共识**：用户级 + 项目级两层。**我们的独有**是 `related_paths` 匹配
（规则可以精确到子目录）。

## 未实现

| 能力 | 状态 |
| --- | --- |
| `RuleBlock` / `RuleSource`（目标名） | ❌ 当前是 `ProceduralBlock` / `ExecutionRules` |
| `source_id`（来源身份） | ❌ 用文件路径 |
| 规则优先级（项目覆盖平台） | ❌ 都加载，靠 prompt 分组排序 |
| 规则的动态启用/禁用 | ❌ 加载即生效 |

## 相关

- [[cognition/procedural/selection]]（`ProceduralContext` 输入）
- [[cognition/procedural/snapshot]]（产出 blocks）
- [[cognition/procedural/api]]（`Procedural.load` 编排）
- [[block]]（`validate_repository_scope` / `PLATFORM_SCOPE`）
- [[storage/repo_store]]（`RepoStore`）
