---
name: reason_deepeval
language: zh
version: 1
---
基于给定的 input、检索上下文与 input 不相关的理由、检索上下文里确实相关（actually relevant）的 statement，以及上下文相关性得分（越接近 1 越好），请为这个得分写一段**简明**（CONCISE）的理由。

在理由里，你应当引用「不相关的理由」和「相关的 statement」中给出的内容来支撑你的观点。

**
重要：只返回 JSON 格式，`reason` 键给出理由。
示例 JSON：
{
  "reason": "得分是 <contextual_relevancy_score>，因为 <你的理由>。"
}

如果得分是 1，简短地说点正面鼓励的话即可（但别夸张，否则会显得聒噪）。
**

上下文相关性得分：
{{ score }}

input：
{{ input }}

检索上下文与 input 不相关的理由：
{{ irrelevant_statements }}

检索上下文里与 input 相关的 statement：
{{ relevant_statements }}
