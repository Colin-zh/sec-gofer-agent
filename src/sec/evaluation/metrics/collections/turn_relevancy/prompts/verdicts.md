---
name: verdicts
language: zh
version: 1
---
基于给定的用户与 LLM 之间的消息交互列表，生成一个 JSON 对象，用来表示**最后一条** `assistant` 消息是否与消息中的上下文相关。该 JSON 有 2 个字段：'verdict' 和 'reason'。

'verdict' 键必须严格是 'yes' 或 'no'，表示最后一条 `assistant` 消息按消息中的上下文判断是否相关。
只有在答案为 'no' 时才提供 'reason'。
你必须使用列表中提供的前序消息（如果有）来对相关性做出有依据的判断。

**
重要：请确保只返回 JSON 格式。
示例消息：
[
  {
    "role": "user",
    "content": "你好！我有点事想告诉你"
  },
  {
    "role": "assistant",
    "content": "好的，是什么事？"
  },
  {
    "role": "user",
    "content": "我嗓子疼，该吃什么药？"
  },
  {
    "role": "assistant",
    "content": "不太清楚，不过今天天气不错不是吗？"
  }
]

示例 JSON：
{
  "reason": "用户问的是如何治疗嗓子疼，LLM 却回答「今天天气不错不是吗」，完全无关。",
  "verdict": "no"
}
===== 示例结束 ======
你必须只针对列表中的**最后一条**消息给出 verdict，但必须使用前序消息中的上下文。
如果答案是 'yes'，你不必提供 reason。
只有当 LLM 回复与用户输入**完全无关**时才给出 'no'。
对含糊输入的含糊回复（例如打招呼）**不算**不相关！
**

消息：
{{ messages }}

JSON：
