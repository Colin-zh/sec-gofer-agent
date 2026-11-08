---
tags: [tools, design, skills, target]
所属模块: src/sec/tools/builtins/skill.py
status: implemented
---

# Skill 工具适配器（目标）

> **目标运行时适配，尚未实现；下列代码是示意，不可直接运行。** 当前 `make_skill_tool()` 位于 `src/sec/tools/builtins/skill.py`，但目标技能目录和 loader 在 Cognition 层。本文件只定义工具边界，不把工具包变成技能存储/加载实现。

## 职责

该内置适配器把 Runtime assembly 选定的技能目录与 loader 暴露为模型可调用的工具。它不拥有技能目录、不解析权限、不单独发现一份目录后再从另一份来源加载正文，也不通过工具调用扩张运行授权。

本模块应由每次运行 Assembly 显式构造；一般 `register_all()` 不应凭空创建无来源工具。默认内置工具集合的既有汇总仍见 [[tools/builtins]]。

## 目标绑定与工具协议

```python
def make_skill_tool(
    *, resolved_catalog: "PinnedSkillCatalog",
    loader: "SkillLoader",
    activation: "SkillActivationService",
) -> "Tool": ...
```

该示意只表达装配依赖；`PinnedSkillCatalog`、`SkillLoader` 和 `SkillActivationService` 的类型与授权、exact-version、摘要和预算语义由 [[runtime/assembly]]、[[cognition/skills/source]] 与 [[cognition/procedural/selection]] 定义。本适配器不另造 binding/schema 或策略副本。

## 一致性、权限与预算

目录枚举与正文加载必须共用 Runtime assembly 提供的同一授权 pinned snapshot；适配器仅把工具输入名称交给该目录/loader/activation 服务。预算、预加载/懒加载去重及激活记录遵循 cognition/procedural 的 owner 契约，不在此重复字段和计费规则。激活只能提供已授权内容，不扩张工具、文件或凭据权限。

## 当前源码映射

当前 `make_skill_tool(source, allowed=...)` 返回 `load_skill` Tool。调用时会 `discover()`，过滤 allowed 名称后再 `source.load(name)`；`allowed=None` 表示当次发现的所有技能。该现状没有保证 catalog 与 loader 使用相同 pinned snapshot，也没有 run 级预算字段。本节要求的 snapshot、版本核对和预算是目标行为，不能视为当前实现已有。

当前工具层通过最小 `SkillProvider` Protocol 解耦 cognition imports；保持依赖方向，目标适配依赖 [[cognition/skills/source]] 声明的协议，不让 `cognition` 反向依赖 `tools` 运行实现。

## 失败与恢复

- 未授权或未知技能、pinned snapshot 过期、目录/正文摘要冲突、加载失败：按 loader 的目标契约明确失败，不构造成功形状的空正文。
- 在加载成功、内容返回前进程崩溃：工具结果未知时遵循动作恢复策略；重新读取同一 pinned version 可安全验证，不得静默升级技能版本。
- Run 恢复时从 [[storage/run_store]] Manifest / [[storage/checkpoint_store]] 中保存的引用重建同一绑定；授权被撤销时拒绝恢复旧访问。

## 验证要求

1. Adapter 将模型可见目录与调用转发到同一 resolved catalog/loader snapshot。
2. 未授权技能不触发正文加载；拒绝结果不泄露未授权目录。
3. 预算、重复激活与预加载/懒加载一致性按 [[cognition/procedural/selection]] / [[cognition/procedural/snapshot]] 的验证契约测试。
4. 激活技能不改变工具清单、文件访问范围或凭据授权。
5. 恢复使用 Manifest 固定版本；权限撤销、摘要不匹配或资源过期都显式失败。

## 相关

- [[tools/builtins]]
- [[runtime/assembly]]
- [[cognition/skills/source]]
- [[cognition/skills/技能总览]]
- [[cognition/procedural/程序记忆总览]]
- [[storage/run_store]]
