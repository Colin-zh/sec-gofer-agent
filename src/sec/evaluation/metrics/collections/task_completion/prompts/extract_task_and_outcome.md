---
name: extract_task_and_outcome
language: zh
version: 1
---
给定一份嵌套的执行轨迹（span 类型可能是 `agent` / `tool` / `llm` / `retriever` / `custom`），请识别两件事：

1. **task** —— 用户在根 agent 输入里表达的任务或目标。
2. **outcome** —— 系统实际做了什么的**严格事实性**描述，只依据轨迹。

任务结果必须是纯事实、严格来自轨迹。
不要使用「成功地」「高效地」「很好地」这类主观措辞。
用平实的语言，逐条列出轨迹里出现的相关动作或产出。

示例：

轨迹（JSON）：

{
  "name": "run",
  "type": "run",
  "duration_ms": 5000,
  "status": "ok",
  "input": "帮我订下周去芝加哥的商务行程。",
  "output": "已给出航班与酒店选项。",
  "children": [
    {
      "name": "flight_search",
      "type": "tool",
      "duration_ms": 800,
      "status": "ok",
      "args": {"destination": "Chicago", "date": "2024-07-10"},
      "result": "找到两个航班：Flight 101、Flight 202",
      "children": []
    },
    {
      "name": "hotel_search",
      "type": "tool",
      "duration_ms": 600,
      "status": "error",
      "args": {"location": "Chicago"},
      "result": "ERROR：该日期无空房",
      "children": []
    }
  ]
}

期望输出：

{
  "task": "订下周去芝加哥的商务行程。",
  "outcome": "系统调用了航班工具，得到两个航班选项；又调用了酒店工具，但返回错误「该日期无空房」，没有拿到酒店结果。"
}

===== 示例结束 =====

**
重要：只返回合法 JSON，且只有 `task` 与 `outcome` 两个键。
**

轨迹：
{{ trace }}

JSON：
