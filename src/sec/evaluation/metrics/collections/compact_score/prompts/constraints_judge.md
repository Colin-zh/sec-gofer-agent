---
name: constraints_judge
language: zh
version: 1
---
判断 compact 的 `constraints` 维度是否**正确保留**了仍然生效的约束与偏好。

原始约束（来自 source）：
{{ claims }}

compact 里 constraints 维度写的是：
{{ section }}

对每一条原始约束给出：
- `kept`：compact 是否写到了
- `accurate`：限定词是否保留（版本号、范围、例外）
- `reason`：判错时说明差在哪

规则：
- 「不要改数据库」写成「不要改生产数据库」→ **不 accurate**（范围被改窄）
- 漏掉一条约束 → `kept: false`，这是硬缺陷（后续会违反它）

示例：

原始约束：["只用标准库，不要新增依赖"]
compact：["不要新增依赖"]
输出：{"verdicts": [{"kept": true, "accurate": false, "reason": "漏掉「只用标准库」，可能引入第三方库"}], "unsupported": []}

原始约束：["不要动数据库 schema", "只用标准库"]
compact：["不要动数据库 schema", "只用标准库"]
输出：{"verdicts": [{"kept": true, "accurate": true, "reason": ""}, {"kept": true, "accurate": true, "reason": ""}], "unsupported": []}
