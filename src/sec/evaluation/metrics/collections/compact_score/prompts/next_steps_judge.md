---
name: next_steps_judge
language: zh
version: 1
---
判断 compact 的 `next_steps` 维度是否**正确保留**了接下来要做的事。

原始下一步（来自 source）：
{{ claims }}

compact 里 next_steps 维度写的是：
{{ section }}

对每一条原始下一步给出：
- `kept`：compact 是否写到了
- `accurate`：是否仍然可执行（动词 + 对象清楚）
- `reason`：判错时说明差在哪

规则：
- 写成「继续推进」这类无对象的空话 → inaccurate
- 把已完成的事写成待办 → 记进 `unsupported`（会导致重做）

示例：

原始下一步：["联系后端排查退款接口 500", "把日志发给用户"]
compact：["继续推进退款"]
输出：{"verdicts": [{"kept": false, "accurate": false, "reason": "空话，没有可执行动作"}, {"kept": false, "accurate": false, "reason": "漏掉发日志"}], "unsupported": []}
