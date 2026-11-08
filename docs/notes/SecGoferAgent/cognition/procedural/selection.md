---
tags: [cognition, procedural, design, selection]
所属模块: src/sec/cognition/procedural/selection.py
status: implemented
---

# 适用范围（selection）

> 对应源码：`src/sec/cognition/procedural/selection.py`（33 行）

## 两个类型

```python
@dataclass(frozen=True, slots=True)
class ProceduralContext:
    """调用方指定的适用范围；相对相关路径以 workspace 为基准。"""
    user_id: str | None = None         # 由 run(user_id=) 注入，调用方不必传
    workspace: Path | None = None      # 相对路径基准
    related_paths: tuple[Path, ...] = ()   # 正在改哪些文件
    selected_skills: tuple[str, ...] = ()  # 只加载这几个技能
    _repository_revisions: tuple[tuple[str, str], ...] = field(
        default=(), repr=False, compare=False
    )                                   # 内部：turn 内钉住的仓库 revision

class ProceduralSource(Protocol):
    """加载当前范围适用的行为规则。"""
    async def load(self, context: ProceduralContext) -> tuple[ProceduralBlock, ...]: ...
```

## 字段设计

### `user_id` —— 由 `run()` 注入

```python
# 调用方写法（不需要传 user_id）
ProceduralContext(selected_skills=("code-review",))

# run() 内部
procedural_context = replace(procedural_context, user_id=user_id)
```

**为什么**：`user_id` 是唯一身份入口（[[runtime/runner]] 决策 1）。
两份独立的 user_id 需要 `raise` 校验相等——这本身就说明不该分开。

**如果调用方传了冲突的值**：`run()` 报错 `derived from run(user_id=...)`。

### `workspace` + `related_paths` —— 规则的项目级匹配

```python
ProceduralContext(
    workspace=Path("/repo/projectX"),
    related_paths=(Path("src/payment/refund.py"),),
)
```

`ExecutionRules` 的匹配逻辑：

```
① workspace ⊆ 规则.workspace ？
② related_paths 落在规则.applies_to 下 ？
→ 都通过才加载
```

**为什么需要**：同一份规则库可以给多个项目用，「支付模块必须双人 review」只对
`src/payment/**` 生效。

### `selected_skills` —— 预加载哪些技能正文

```python
ProceduralContext(selected_skills=("code-review",))
# → 正文注入 system prompt（每 turn）
```

| 值 | 行为 |
| --- | --- |
| `()`（默认） | 只给元数据，模型调 `load_skill` 按需取 |
| `("code-review",)` | 该技能正文**预注入**（省一次工具往返） |
| 多个 | 全部预注入（注意 token 成本） |

**什么时候用**：

| 场景 | 理由 |
| --- | --- |
| 命令式触发（`/review`） | 用户明确要了，不该让模型再判断 |
| 短技能必用（输出格式约定） | 不加载就答错 |
| 权限限定 | 该用户只授权这几个技能 |

### `_repository_revisions` —— 内部字段

```python
_repository_revisions: tuple[tuple[str, str], ...] = field(repr=False, compare=False)
```

**用途**：`Procedural.load()` 在 turn 开始时算出所有仓库的 HEAD，写进这里；
后续所有 source 读**同一个 revision**。

**为什么需要**：并发发布时，「规则的 v1 + 技能的 v2」会让行为不一致。

**`repr=False, compare=False`**：它是内部状态，不进 repr/eq（否则两个语义相同的
context 会因为 revision 不同而不等）。

## `ProceduralSource` 协议

```python
class ProceduralSource(Protocol):
    async def load(self, context: ProceduralContext) -> tuple[ProceduralBlock, ...]: ...
```

**实现者**：[[cognition/procedural/sources]]（`UserProfile` / `ExecutionRules`）。

**为什么是 Protocol 而不是基类**：第三方可以自定义 source（如从数据库读规则），
不需要继承。

## 关键决策

### 决策 1：`ProceduralContext` 是「本次运行的说明书」

| 字段 | 回答 |
| --- | --- |
| `user_id` | 谁 |
| `workspace` | 在哪个项目 |
| `related_paths` | 正在改哪些文件 |
| `selected_skills` | 只加载哪几个技能 |

**类比**：

| 字段 | 类比 |
| --- | --- |
| `user_id` | 谁的员工手册 |
| `workspace` | 你在哪个部门 |
| `related_paths` | 你在改哪个模块 → 找「支付部门规章」而不是「前端规章」 |
| `selected_skills` | 只借这 2 本书，不是全馆 |

### 决策 2：不用 `ProceduralContext` 承载执行状态

**没有**：`turn` / `step` / `budget` / `checkpoint`。

**为什么**：context 是「输入」（调用的参数），执行状态是「运行中数据」。
混在一起会让「同一个 context 在不同时刻行为不同」。

### 决策 3：`related_paths` 是相对 `workspace` 的

```python
ProceduralContext(workspace=Path("/repo"), related_paths=(Path("src/a.py"),))
# → 实际路径 = /repo/src/a.py
```

**为什么**：仓库可以在任何位置；用相对路径让配置可移植。

## 相关

- [[cognition/procedural/sources]]（谁消费 context）
- [[cognition/procedural/api]]（`Procedural.load` 入口）
- [[cognition/procedural/snapshot]]（加载结果）
- [[runtime/runner]]（谁注入 `user_id`）
