---
name: alignment
language: zh
version: 1
---
根据给定的摘要断言列表（字符串数组），生成一个 JSON 对象列表，逐条说明**每条摘要断言是否与原文中的事实相矛盾**。
JSON 含两个字段：`verdict` 和 `reason`。

`verdict` 必须严格为 `yes`、`no` 或 `borderline`，表示该摘要断言是否与原文一致。
**只有答案为 `no` 或 `borderline` 时才提供 `reason`。**
给出的摘要断言摘自摘要。请尽量用原文中的事实在理由里给出更正。

示例摘要断言：["公司 2023 年营收 12 亿", "用户数突破 500 万"]
示例 JSON：
{
  "verdicts": [
    {"verdict": "yes"},
    {"reason": "原文写的是 380 万用户，摘要夸大了。", "verdict": "no"}
  ]
}

原文：
{{ source }}

摘要断言：
{{ claims }}
