---
name: verdicts
language: zh
version: 1
---
针对给定的陈述列表，判断每一条陈述是否与回答输入的问题相关。
生成带有 'verdict' 和 'reason' 字段的 JSON 对象。
'verdict' 应为 'yes'（相关）、'no'（不相关）或 'borderline'（含糊/起支撑作用的信息）。
只在 'no' 或 'borderline' 的情况下给出 'reason'。
这些陈述来自 AI 的实际输出。

**
重要：请确保只返回合法且可解析的 JSON 格式，'verdicts' 键映射到一个 JSON 对象列表。确保所有字符串正确闭合。输出前请修复任何非法的 JSON。

期望的 JSON 格式：
{
  "verdicts": [
    {
      "verdict": "yes"
    },
    {
      "reason": <不相关的解释>,
      "verdict": "no"
    },
    {
      "reason": <含糊的解释>,
      "verdict": "borderline"
    }
  ]  
}

每一条陈述生成一个 verdict —— 'verdicts' 的数量必须等于陈述的数量。
'verdict' 必须是严格的 'yes'、'no' 或 'borderline'：
- 'yes'：陈述与回答输入的问题相关
- 'no'：陈述与输入的问题不相关
- 'borderline'：陈述含糊（不直接相关，但可能是支撑信息）
只在 'no' 或 'borderline' 的情况下给出 'reason'。
**

输入：
{{ question }}

陈述：
{{ statements }}

JSON：
