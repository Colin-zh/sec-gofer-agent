---
tags: [tools, design, registry]
所属模块: src/sec/tools/registry.py
---

# 工具注册表设计

> 对应源码：`src/sec/tools/registry.py`

## 职责（先看这个）

**注册表 = 工具的「花名册」**。把工具按名字登记起来，loop 按模型返回的工具名查到对应工具。

```python
registry = ToolRegistry()
registry.register(get_weather)          # 登记
tool = registry.get("get_weather")      # 按名字查找
specs = registry.specs()                # 拿所有工具规范（发给模型）
```

## 核心抽象（重点代码 + 说明）

```python
class ToolRegistry:
    def register(self, tool: Tool) -> None: ...   # 名称重复抛 ValueError
    def get(self, name: str) -> Tool | None: ...  # 按名称查找
    @property
    def tools(self) -> tuple[Tool, ...]: ...      # 注册顺序的工具列表
    def specs(self) -> list[ToolSpec]: ...        # 模型可见规范（发给 provider）
```

**关键设计**：`specs()` 是 provider 工具转换的**直接输入**（`openai_provider` 直接消费 `.parameters` 转厂商格式）。注册表只管理不执行——校验、授权、执行由 loop 与 guardrails 负责。

## 关键决策

### 决策 1：中性容器（只管理不执行）

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 注册表也执行 | register + invoke 都收在 registry | 集中 | 执行/授权与登记耦合 | 低 |
| B. 只管理不执行 | 只登记/查找/提供 specs | 职责单一 | 执行由 loop 派发 | 高 |

**选择 B**。

### 决策 2：名称唯一，重复抛错

| 方案 | 思路 | 优点 | 代价 | 扩展性 |
| --- | --- | --- | --- | --- |
| A. 静默覆盖 | 同名覆盖旧工具 | 简单 | 工具被意外替换，难排查 | 低 |
| B. 重复抛错 | 同名报 ValueError | 冲突显式暴露 | 需手动处理冲突 | 高 |

**选择 B**。工具名是模型调用的标识，冲突不可静默。

## 对应实现

> `src/sec/tools/registry.py` 的公开符号（按定义顺序）。改代码前先看这张表定位。

| 行 | 符号 | 说明 |
| --- | --- | --- |
| 12 | `class ToolRegistry` | 按唯一名称管理工具绑定。 |

## 相关

- [[tool]]（Tool / ToolSpec）
- [[builtins]]（内置工具）
- [[mcp总览]]（MCP 外部工具）
- [[openai_provider]]（消费 specs 转厂商格式）
- [[工具总览]]
- [[工具总览]]
