---
tags: [cognition, procedural, design]
所属模块: src/sec/cognition/procedural/user_profile.py
status: implemented
---

# 用户偏好（user_profile）

> 对应源码：`src/sec/cognition/procedural/user_profile.py`
> 底座：[[cognition/procedural/repository]]

## 职责

`UserProfile` 是「单文件 source」：整篇 `USER.md` 读进 system prompt，受 `user_id` 约束。

```python
UserProfile("profiles/USER.md", repo_factory=user_repos)      # 每用户一份
UserProfile("~/.sec-memory/USER.md", user_id="alice")          # 固定路径 + 固定用户
```

产出：`ProceduralBlock(category="user_preference", content=全文)`

## 和 `ExecutionRules` 的核心差异

| | `UserProfile` | [[cognition/procedural/execution_rules]] |
| --- | --- | --- |
| category | `user_preference` | `execution_rule` |
| 语义 | **可被覆盖的默认值** | **必须遵守的约束** |
| 谁能改 | 用户自己 | 平台 / 项目维护者 |
| 隔离维度 | `user_id` | `workspace` + `applies_to` |

`ProceduralSnapshot.render()` 的分组也体现了这一点：

```text
## Mandatory execution rules: ...      ← 不可违反
## User preference defaults: ...       ← 「默认值」，当前请求可以推翻
```

**见** [[cognition/procedural/contract]] 的 `_CONTEXT_POLICY`：
「User preferences below are defaults; explicit current user requests may override
them, but not mandatory execution rules.」

## 两个配置维度

### 维度 1：路径来源

```python
UserProfile("profiles/USER.md", repository=repo)     # 仓库内的相对路径
UserProfile("/abs/path/USER.md")                     # 普通磁盘文件
```

仓库模式只能读**已发布**内容（`_read_repository_block` 走 `RepoStore`）；
磁盘模式直接 `read_text`，文件不存在就报错。

### 维度 2：归属校验

```python
UserProfile("profiles/USER.md", repository=repo)      # user_id 自动取 repo.scope
UserProfile("profiles/USER.md", user_id="alice")      # 显式绑定
```

| 情况 | 行为 |
| --- | --- |
| `user_id` 与 `repository.scope` 不一致（构造时） | `ValueError` |
| 本次 run 的 `user_id` 与 `self._user_id` 不一致（load 时） | **返回空**（不加载，不报错） |
| 仓库 scope 非 `PLATFORM_SCOPE` 且与 run user 不符 | `ProceduralError`（`validate_repository_scope`） |

**为什么 load 时不匹配返回空而不是报错**：一个 `Procedural` 实例可能被多个用户
共享，每个用户只加载自己那份 —— 别人的不存在是正常状态。

## 关键决策

### 决策 1：整篇注入，不切分

用户偏好通常几十行，整篇进 prompt 成本可接受，且**规则类内容不能切**——
"用中文回答" 和 "不要用 emoji" 分块注入可能只命中一条。

对比技能：技能正文可能几千行，所以走渐进式披露（[[cognition/procedural/skills/技能总览]]）。

### 决策 2：不由 LLM 提取，直接读文件

用户偏好是**人写的声明**，不是从对话里推断的。

对比 `Memory.remember`：事实记忆靠 LLM 抽取（从「我喜欢简洁」推出「用户偏好简洁」），
因为用户的表达是自然的、不完整的。偏好文件是显式维护的，读取即可。

## 未实现

| 能力 | 状态 |
| --- | --- |
| 多文件合并（`USER.md` + `USER.local.md`） | ❌ 一个实例一个文件 |
| 偏好冲突检测（两份文件说反话） | ❌ 都注入，靠 prompt 排序 |
| 由 `Memory` 自动生成 `USER.md` | ❌ 当前只有 `ProceduralMaintainer` 能写，且需要显式配置 |

## 对应实现

> `src/sec/cognition/procedural/user_profile.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 24 | `class UserProfile` | 显式配置 USER.md 路径；可绑定用户，避免跨用户加载。 |

## 相关

- [[cognition/procedural/repository]]（仓库解析底座）
- [[cognition/procedural/execution_rules]]（强制规则）
- [[cognition/procedural/contract]]（渲染成 system prompt 段）
- [[cognition/procedural/程序记忆总览]]（三类对照）
- [[cognition/block]]（`ProceduralBlock` / `validate_repository_scope`）
