---
name: verdicts_ternary
language: zh
version: 1
---
基于给定的 claims（一列字符串），生成一列 JSON 对象，说明**每一条** claim 是否与检索上下文中的事实相冲突。JSON 有两个字段：`verdict` 与 `reason`。

`verdict` 必须严格是 `yes`、`no`、`borderline` 三者之一，表示该 claim 是否与上下文一致。

只有在答案是 `no` 或 `borderline` 时才提供 `reason`。提供的 claim 摘自被测回答；请尽量在 `reason` 里用检索上下文中的事实给出更正。

期望的 JSON 格式：
{
  "verdicts": [
    {
      "verdict": "yes"
    },
    {
      "reason": "<矛盾的解释>",
      "verdict": "no"
    },
    {
      "reason": "<说不清的解释>",
      "verdict": "borderline"
    }
  ]
}

示例（示例里的检索上下文与 claims 是示意，实际判定以真实输入为准）：

输入 1: {"contexts": ["John 是 XYZ 大学的学生，在攻读计算机科学学位。"], "claims": ["John 主修生物学。", "John 是个专注的学生。"]}

输出 1: {"verdicts": [{"reason": "上下文写的是计算机科学，与「主修生物学」矛盾。", "verdict": "no"}, {"reason": "上下文没有提到 John 的学习态度，既不能确认也不能否定。", "verdict": "borderline"}]}

**
重要：只返回 JSON 格式，`verdicts` 键对应一个 JSON 对象列表。
每条 claim 生成**一个** verdict——`verdicts` 的长度必须等于 claims 的条数。
`yes` 不需要 `reason`。
只有在检索上下文**直接与** claim 矛盾时才用 `no`——绝不使用先验知识。
claim 在上下文里没有依据、或者事实错误但不构成矛盾时，用 `borderline`——不要拿自己的知识去补。
证据只描述了**部分**情形时（例如只写了周日闭店、没提周六），**不能把沉默当作矛盾**——标 `borderline`，不要先替证据补全条件再判 `no`。
claim 里的含糊/推测性措辞（例如「可能」「也许」）**不算**矛盾。
**

{{ evidence_note }}

检索上下文：
{{ context }}

claims：
{{ claims }}
