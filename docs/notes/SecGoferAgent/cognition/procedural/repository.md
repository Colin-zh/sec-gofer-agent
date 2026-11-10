---
tags: [cognition, procedural, design, repository]
所属模块: src/sec/cognition/procedural/repository.py
status: implemented
---

# 仓库解析与用户仓库路由（repository）

> 对应源码：`src/sec/cognition/procedural/repository.py`
> 使用方：[[cognition/procedural/user_profile]]、[[cognition/procedural/execution_rules]]

## 职责

`UserProfile` / `ExecutionRules` 的共同底座：**这次运行该读哪个 Git 仓库**。

```python
ExecutionRules("rules/global.md", repository=platform_repo)      # 固定平台仓库
UserProfile("profiles/USER.md", repo_factory=user_repos)         # 每用户一个
ExecutionRules("rules/a.md")                                     # 不绑仓库（本地文件）
```

## 三个成员

| 名称 | 类型 | 职责 |
| --- | --- | --- |
| `RepositoryResolver` | mixin | `repository`（固定）vs `repo_factory`（按用户）二选一 |
| `ScopedRepoStore` | 类 | 按 `user_id` 路由到用户仓库（LRU） |
| `_safe_user_segment` | 函数 | 防目录穿越（`user_id` 拼进路径） |
| `_source_repository` / `_repository_revision` / `_load_revision` | 函数 | 鸭子类型探测 + turn 内钉住 revision |

## `RepositoryResolver` —— 构造时不知道用户

```python
class RepositoryResolver:
    def repository_for(self, context: ProceduralContext) -> RepoStore | None:
        if self._repo_factory is None:
            return self._repository
        if not context.user_id:
            raise ProceduralError("repo_factory requires a nonempty run user_id")
        return self._repo_factory(context.user_id)
```

**为什么需要**：多用户部署下，一个 `UserProfile` 实例要服务所有用户，
构造时无法知道「这次是哪个用户」。

| 配置 | `repository_for(context)` 返回 |
| --- | --- |
| `repository=platform_repo` | 固定仓库（平台共享） |
| `repo_factory=user_repos` | `user_repos(context.user_id)`（每用户） |
| 都没传 | `None`（走文件系统路径） |

**互斥校验**：同时传 `repository` 和 `repo_factory` → 构造时 `ValueError`。

**为什么是 mixin 而不是基类**：两个子类的其他字段完全不同（一个是 profile、
一个是 rules），只有仓库解析这一小块共享。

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
        cached = self._cache.get(segment)
        if cached is not None:
            self._cache.move_to_end(segment)      # LRU 刷新
            return cached
    # 锁外构造（慢：os.walk + git 命令）
    repository = RepoStore(self._base / segment, scope=user_id, initialize=True)
    with self._lock:
        existing = self._cache.get(segment)       # 并发首访问：别人可能先建好
        if existing is not None:
            return existing
        self._cache[segment] = repository
        if len(self._cache) > self._max:
            self._cache.popitem(last=False)
        return repository
```

**为什么锁外构造**：`RepoStore.__init__` 几十毫秒，持锁会阻塞所有其他用户。

**代价**：并发首访问同一用户会构造两次（浪费但正确——后者被丢弃）。

## `_safe_user_segment` —— 防目录穿越

`user_id` 会被拼进磁盘路径（`/data/users/<user_id>`）。没有校验的话
`user_id="../.."` 会逃出 `base_path`，读写任意位置。

| 检查 | 拦什么 |
| --- | --- |
| 空 / `.` / `..` | 相对路径穿越 |
| `/` / `\` | 多级路径 |
| 控制字符（`\x00`–`\x1f`, `\x7f`） | OS 层面的路径截断 |

和 [[utils/paths]] 的分工：`checked_path` 管「**读**文件时的路径」，这里管
「**拼**路径时的目录名」。

## 决策：`_source_repository` 用鸭子类型，不加 Protocol 方法

```python
def _source_repository(source: object, context: ProceduralContext) -> RepoStore | None:
    resolver = getattr(source, "repository_for", None)
    if not callable(resolver):
        return None
    repository = resolver(context)
    return repository if isinstance(repository, RepoStore) else None
```

**为什么不用 Protocol**：`ProceduralSource` 是**公开协议**，加 `repository_for`
会破坏第三方实现（他们只想实现 `load`）。

## 未实现

| 能力 | 状态 |
| --- | --- |
| 仓库级并发控制（同一仓库被多 run 同时写） | ❌ `RepoStore` 内部有锁，跨进程靠 git |
| LRU 的 TTL（长时间不用的仓库自动卸载） | ❌ 只有容量上限 |
| 仓库健康检查（损坏时的修复） | ❌ `RepoStore` 构造时校验，之后不复查 |

## 对应实现

> `src/sec/cognition/procedural/repository.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 21 | `class RepositoryResolver` | 仓库解析：`repository`（固定）与 `repo_factory`（按 `context.user_id`）二选一。 |
| 82 | `class ScopedRepoStore` | 按 `user_id` 路由到独立用户仓库（LRU 缓存，避免每请求重建）。 |

## 相关

- [[cognition/procedural/user_profile]]（`USER.md`）
- [[cognition/procedural/execution_rules]]（`rules/*.md`）
- [[cognition/procedural/程序记忆总览]]（三类对照 + 再导出）
- [[storage/repo_store]]（`RepoStore` 本体）
- [[block]]（`validate_repository_scope` / `PLATFORM_SCOPE`）
- [[utils/paths]]（读取时的路径校验）
