---
name: reason
language: zh
version: 1
---
下面是一段对话中摘出的若干条「不相关」说明。你对这段对话了解很少。这是一个字符串列表，解释为什么那些 'assistant' 消息与 'user' 消息不相关。

给定相关性得分（0~1，表示对话中 AI 消息整体的不相关程度，**越高越好**），请**简洁地**归纳这些不相关之处，用来解释这个分数。

**
重要：请确保只返回 JSON 格式，'reason' 键给出理由。
示例 JSON：
{
  "reason": "得分为 <relevancy_score>，原因是 <your_reason>。"
}

在最终理由里一定要指明**是哪条消息**、**什么信息**不相关。
请让理由读起来像是你从这些不相关之处里读懂了对话中的 `assistant` 消息。
**

相关性得分：
{{ score }}

不相关之处：
{{ irrelevancies }}

JSON：
