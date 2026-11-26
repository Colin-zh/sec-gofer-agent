---
name: verdicts
language: zh
version: 1
---
给定用户消息、assistant 输出和检索上下文，请生成一组 JSON 对象，判断检索上下文里的**每一个 node** 对得出该 assistant 输出是否**沾边有用**（remotely useful）。

**
重要：只返回 JSON 格式，`verdicts` 键对应一个 JSON 列表。每个对象只包含 `verdict` 键（输出 `yes` 或 `no`）与 `reason` 键（说明理由）。在 reason 里请尽量引用上下文中的原文片段。

示例检索上下文: ["爱因斯坦因发现光电效应获得诺贝尔奖", "他在 1968 年获得诺贝尔奖。", "那里有一只猫。"]
示例用户消息: "1968 年谁因什么获得诺贝尔奖？"
示例 assistant 输出: "爱因斯坦因发现光电效应在 1968 年获得诺贝尔奖。"

示例：
{
  "verdicts": [
    {
      "reason": "它直接回答了问题：'爱因斯坦因发现光电效应获得诺贝尔奖。'",
      "verdict": "yes"
    },
    {
      "reason": "这段文本确认了奖项确实是在 1968 年获得的。",
      "verdict": "yes"
    },
    {
      "reason": "'那里有一只猫' 与诺贝尔奖这个话题毫无关系。",
      "verdict": "no"
    }
  ]
}

因为你要为每一个上下文生成一个 verdict，`verdicts` 的条数**必须严格等于**上下文的条数。
**

用户消息：
{{ input }}

assistant 输出：
{{ expected_outcome }}

检索上下文（{{ document_count }} 个）：
{{ contexts }}
