---
tags: [cognition, procedural, design]
所属模块: src/sec/cognition/procedural/execution_rules.py
status: implemented
---

# 执行规则（execution_rules）

> 对应源码：`src/sec/cognition/procedural/execution_rules.py`
> 底座：[[cognition/procedural/repository]]

## 职责

`ExecutionRules` 是**必须遵守**的约束，可按工作区 / 路径子树生效。

```python
# 平台级：所有人、所有项目
ExecutionRules("rules/global.md", repository=platform_repo)

# 项目级：只在某个 workspace 生效
ExecutionRules("rules/payment.md", repository=platform_repo,
               workspace=Path("/repo"), applies_to=("src/payment",))
```

产出：`ProceduralBlock(category="execution_rule", content=全文)`

## 三级匹配 `applies()`

```python
def applies(self, context: ProceduralContext) -> bool:
    validate_repository_scope(self.repository_for(context), context)   # ① 仓库归属
    if self._workspace is None:
        return True                       # 无 workspace 限制 → 全局规则
    if context.workspace is None:
        raise ProceduralError("workspace-scoped execution rules require a run workspace")
    workspace = context.workspace.resolve()
    if not workspace.is_relative_to(self._workspace):
        return False                      # ② workspace 不匹配
    if not self._applies_to:
        return True                       # 无路径限制 → 项目级全局
    paths = tuple((workspace / p).resolve() for p in context.related_paths)
    return any(p.is_relative_to(root) for p in paths for root in self._applies_to)  # ③ 路径匹配
```

| 级 | 输入 | 举例 |
| --- | --- | --- |
| ① 仓库归属 | `repository.scope` | 用户 A 的仓库规则不能被用户 B 读 |
| ② 工作区 | `context.workspace` | 「本项目禁用某些 API」 |
| ③ 路径子树 | `context.related_paths` | 「`src/payment/**` 必须双人 review」 |

**为什么要三级**：规则库同时服务多个项目。「支付模块必须双人 review」只对
`src/payment/**` 生效，对 `docs/` 无意义。

**`applies()` 不读文件**：先判断要不要，再决定读不读。省 IO，也让
`ProceduralMaintainer` 能在不读正文的情况下列出「本次适用的规则」。

## 构造期的严格校验

```python
ExecutionRules("rules/a.md", workspace=Path("/repo"), applies_to=("src/a",))
```

| 情况 | 行为 |
| --- | --- |
| 传了 `applies_to` 但没传 `workspace` | `ValueError`（无法解析相对路径） |
| `applies_to` 逃出 `workspace` | `ValueError`（`is_relative_to` 检查） |

**为什么构造期就报**：配错路径是**部署错误**，不该等到第一次 run 才暴露。

## 运行期的两种报错

| 情况 | 行为 |
| --- | --- |
| workspace 级规则 + run 没有 `workspace` | `ProceduralError`（**报错**） |
| workspace 不匹配 | 返回 `False`（**静默跳过**） |
| `related_paths` 不匹配任何 `applies_to` | 返回 `False`（**静默跳过**） |

**为什么「缺 workspace」是报错而不是跳过**：配置了 workspace 级规则却跑了
无 workspace 的 run，说明调用方漏传了参数——静默跳过会让「规则没生效」无法察觉。

## 关键决策

### 决策 1：规则不跟 `user_id` 走

| 资源 | 隔离维度 | 理由 |
| --- | --- | --- |
| `UserProfile` | `user_id` | 「我的偏好」天然按人 |
| `ExecutionRules` | `workspace` + `applies_to` | 「支付模块要双人 review」按项目 |

**如果规则跟用户走**：「每个用户一份规则库」= 安全策略失去统一性。
规则是**平台资产**。

### 决策 2：全量注入，不做优先级合并

现在所有适用的规则都加载，靠 prompt 分组排序（`## Mandatory execution rules`
按加载顺序）。

**没做「项目规则覆盖平台规则」**：规则冲突时谁赢，需要显式声明（比如 YAML 里
写 `priority`）。当前没这个需求，强行加会让「为什么这条生效」变难排查。

### 决策 3：`applies()` 与 `load()` 分离

```python
if not self.applies(context):     # 先判要不要
    return ()
# 再读文件
```

**收益**：`ProceduralMaintainer` 可以只调 `applies()` 列出适用规则，不读全文。

## 未实现

| 能力 | 状态 |
| --- | --- |
| 规则优先级（项目覆盖平台） | ❌ 都加载，靠 prompt 排序 |
| 规则的动态启用/禁用 | ❌ 加载即生效 |
| 规则的版本冲突检测 | ❌ 多版本共存时都注入 |
| `RuleBlock` / `RuleSource`（目标命名） | ❌ 当前是 `ProceduralBlock` / `ExecutionRules` |

## 对应实现

> `src/sec/cognition/procedural/execution_rules.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 25 | `class ExecutionRules` | 调用方配置的可信规则；可限制工作区和相关路径子树。 |

## 相关

- [[cognition/procedural/repository]]（仓库解析底座）
- [[cognition/procedural/user_profile]]（可覆盖的偏好）
- [[cognition/procedural/contract]]（`ProceduralContext.workspace` / `related_paths`）
- [[cognition/procedural/contract]]（渲染成 system prompt 段）
- [[cognition/procedural/程序记忆总览]]（三类对照）
