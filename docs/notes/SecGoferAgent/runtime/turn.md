---
tags: [runtime, harness]
所属模块: src/sec/runtime/turn.py
status: implemented
---

# 运行时投影（Turn）

> 对应源码：`src/sec/runtime/turn.py`
> 上游：[[runtime/runner]]（维护）、[[runtime/assembly]]（`from_assembled`）

## 职责

「当前这一轮是谁、要干什么」——一次 `run_loop` 的完整输入。

**为什么单独成类型**：交接/续跑时 runner 要在多次 `run_loop` 之间保存四个值
（`registry` / `prompt` / `task` / `user_appended`）。散着放时靠人记得在每个分支
同步——历史上漏同步出过 bug（`current_task` 忘了更新 → 用错的检索 query）。

## 字段

```python
@dataclass(frozen=True, slots=True)
class Turn:
    registry: ToolRegistry        # 工具面
    prompt: str                   # system prompt（instructions）
    task: str                     # 这一轮要干什么（也是检索 query）
    user_appended: bool = False   # runner 是否已写 user 消息
    corpora: tuple[str, ...] = () # 知识库范围
```

## 三条迁移

| 方法 | 场景 | 改什么 |
| --- | --- | --- |
| `hand_off(request)` | 交接 | registry / prompt / task 全换，`corpora` 清空 |
| `reject(text)` | 交接被拒 | 只换 task |
| `with_task(text)` | 续跑 / 自愈 | 只换 task |

**`hand_off` 清空 `corpora`**：交接目标的语料范围由它自己决定，
继承父的范围等于越权。

## 两条构造路径

```python
# 编程式（Agent）
Turn(registry=agent.registry(), prompt=agent.instructions, task=...)

# 声明式（AgentDefinition）
Turn.from_assembled(assemble(definition, resolver=...), task)
```

这是 [[evaluation/harness]] 里「一次 run_loop 只读一个 `AssembledRun`」的落实：
两条路径最终都是同一个 `Turn` 类型。

## 未实现

| 能力 | 状态 |
| --- | --- |
| `Turn` 直接持有 `AssembledRun`（而非拆字段） | ⏸ 编程式 `Agent` 造不出 `AssembledRun`（缺 definition），拆字段是双轨下的最小公约数 |
| `skill_pins`（技能 revision） | ⏸ 字段已留，声明式路径尚未填 |

## 对应实现

> `src/sec/runtime/turn.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 33 | `class Turn` | 当前这一轮「是谁、要干什么」。 |

## 相关

- [[runtime/runner]]（维护 `Turn` 的循环）
- [[runtime/assembly]]（`AssembledRun`）
- [[runtime/loop]]（消费 `Turn` 的字段）
- [[runtime/handoff]]（`hand_off` 的来源）
