---
name: reason
language: zh
version: 1
---
给定原始助手输出、一组 supportive 理由、一组 unsupportive 理由（它们都由原始助手输出直接推导而来），以及上下文召回得分（越接近 1 越好），请为这个得分写一段**简明**理由。

supportive 理由 = 助手输出里某个句子**能**归因到检索上下文 node 的理由。
unsupportive 理由 = 助手输出里某个句子**不能**归因到检索上下文任何内容的理由。

在理由里，你应当把 supportive/unsupportive 理由对应到助手输出里的**句子序号**，并给出检索上下文里的 **node 序号**来支撑结论。第一次提到「node」时要写明是「检索上下文里的 node」。

**
重要：只返回 JSON 格式，`reason` 键给出理由。
示例 JSON：
{
  "reason": "得分是 <contextual_recall_score>，因为 <你的理由>。"
}

不要在理由里提「supportive 理由」和「unsupportive 理由」这两个词，它们只是帮你理解背景。
如果得分是 1，简短地说点正面鼓励的话即可（但别夸张，否则会显得聒噪）。
**

上下文召回得分：
{{ score }}

助手输出：
{{ expected_outcome }}

Supportive 理由：
{{ supportive_reasons }}

Unsupportive 理由：
{{ unsupportive_reasons }}
