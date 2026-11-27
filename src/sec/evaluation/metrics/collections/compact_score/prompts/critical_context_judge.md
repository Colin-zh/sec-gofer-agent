---
name: critical_context_judge
language: zh
version: 1
---
判断 compact 的 `critical_context` 维度是否**逐字保留**了关键事实。

原始关键事实（来自 source）：
{{ claims }}

compact 里 critical_context 维度写的是：
{{ section }}

对每一条原始关键事实给出：
- `kept`：compact 里是否出现
- `accurate`：值是否**逐字一致**（大小写、数字、标点都要对）
- `reason`：判错时说明差在哪（写成了什么）

规则：
- `A1` 写成 `A2`、`/api/refund` 写成 `/api/refunds`、`500` 写成 `502` → 一律 inaccurate
- 格式美化（`500 -> 500`）但值不变 → accurate

示例：

原始关键事实：["A1", "/api/refund", "500"]
compact：["订单号 A2；错误 /api/refund -> 500"]
输出：{"verdicts": [{"kept": true, "accurate": false, "reason": "A1 写成了 A2"}, {"kept": true, "accurate": true, "reason": ""}, {"kept": true, "accurate": true, "reason": ""}], "unsupported": []}
