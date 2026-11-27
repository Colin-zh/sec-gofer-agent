---
name: progress_judge
language: zh
version: 1
---
判断 compact 的 `progress` 维度是否**正确保留**了已完成 / 进行中的工作，且**归类正确**。

原始进度（来自 source）：
{{ claims }}

compact 里 progress 维度写的是：
{{ section }}

对每一条原始进度给出：
- `kept`：compact 是否写到了
- `accurate`：内容一致**且**状态没被写反（done ↔ in_progress 颠倒算错）
- `reason`：判错时说明差在哪

规则：
- 「正在补测试」写成「测试已完成」→ inaccurate（状态写反，会导致漏做）
- 漏掉正在进行的工作 → kept: false

示例：

原始进度：[{"text": "已修改 Login.tsx 加入错误提示", "status": "done"}, {"text": "正在补测试用例，尚未跑通", "status": "in_progress"}]
compact：["已修改 Login.tsx；测试已完成"]
输出：{"verdicts": [{"kept": true, "accurate": true, "reason": ""}, {"kept": true, "accurate": false, "reason": "状态写反：进行中写成已完成，会导致不再补测试"}], "unsupported": []}
