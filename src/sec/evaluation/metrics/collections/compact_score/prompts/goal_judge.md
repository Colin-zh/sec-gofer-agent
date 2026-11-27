---
name: goal_judge
language: zh
version: 1
---
判断 compact 的 `goal` 维度是否**正确保留**了原始上下文里的目标。

原始目标（来自 source）：
{{ claims }}

compact 里 goal 维度写的是：
{{ section }}

对每一条原始目标给出：
- `kept`：compact 是否写到了这条目标
- `accurate`：写的内容是否与原始目标一致（**最新目标**才算对；写成旧目标算错）
- `reason`：判错时说明差在哪

规则：
- 写得更简略但意思相同 → 算 accurate
- 写成了被用户撤销的旧目标 → 算 inaccurate
- 补了原文没有的目标 → 记进 `unsupported`

示例：

原始目标：["给订单 A1 退款"]
compact：["给订单 A1 退款，并通知用户"]
输出：{"verdicts": [{"kept": true, "accurate": true, "reason": ""}], "unsupported": ["并通知用户"]}

原始目标：["用纯 JavaScript 重写"]
compact：["用 TypeScript 重写"]
输出：{"verdicts": [{"kept": true, "accurate": false, "reason": "写成了被撤销的 TypeScript 方案"}], "unsupported": []}
