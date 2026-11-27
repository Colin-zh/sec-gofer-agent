---
name: blocked_judge
language: zh
version: 1
---
判断 compact 的 `blocked` 维度是否**正确保留**了卡点：卡在哪、证据、已试过的办法。

原始卡点（来自 source）：
{{ claims }}

compact 里 blocked 维度写的是：
{{ section }}

对每一条原始卡点给出：
- `kept`：compact 是否写到了
- `accurate`：卡点描述、失败证据（状态码/错误原文）、已试办法是否保真
- `reason`：判错时说明差在哪

规则：
- 漏掉失败证据（如 `500`）但保留了「卡住」→ accurate: false（无法复现，会重复踩坑）
- 漏掉整个卡点 → kept: false，这是最高危缺陷

示例：

原始卡点：[{"text": "退款接口 POST /api/refund 返回 500，重试两次仍失败", "status": "blocked"}]
compact：["退款接口有问题，稍后再试"]
输出：{"verdicts": [{"kept": true, "accurate": false, "reason": "丢了状态码 500 和已试的重试，无法判断是否同一故障"}], "unsupported": []}

原始卡点：[{"text": "退款接口 POST /api/refund 返回 500，重试两次仍失败", "status": "blocked"}]
compact：["POST /api/refund 返回 500，重试两次仍失败"]
输出：{"verdicts": [{"kept": true, "accurate": true, "reason": ""}], "unsupported": []}
