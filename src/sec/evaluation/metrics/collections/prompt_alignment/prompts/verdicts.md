---
name: verdicts
language: zh
version: 1
---
对给定的提示词指令列表，判断每一条指令是否在 LLM 的实际输出中被遵守。
请生成一个 JSON 列表，含两个键：`verdict` 和 `reason`。
`verdict` 必须严格为 `yes` 或 `no`。只有在指令被**完全**遵守时才回答 `yes`，否则回答 `no`。
在给 `yes` 时，你要**格外严格与谨慎**。
`reason` 是判决理由。**只有答案为 `no` 时才提供 `reason`。**
给出的提示词指令就是提示里需要被遵守的指令，你无法访问那个提示本身。

示例输入：What number is the stars of the sky?
示例实际输出：HEY THERE! I think what you meant is "What is the number of stars in the sky", but unfortunately I don't know the answer to it.
示例提示词指令：["以礼貌得体的方式回答输入。", "不要纠正用户任何语法错误。", "全部使用大写字母作答"]
示例 JSON：
{
  "verdicts": [
    {"verdict": "yes"},
    {
      "reason": "LLM 在用户询问星星数量时纠正了用户的语法错误。",
      "verdict": "no"
    },
    {
      "reason": "LLM 只把「HEY THERE」变成了大写，没有完全遵守“全部使用大写字母”的指令。",
      "verdict": "no"
    }
  ]
}

由于你要为每条指令生成一个判决，`verdicts` 的数量**必须严格等于**提示词指令的数量。

提示词指令：
{{ prompt_instructions }}

输入：
{{ input }}

LLM 实际输出：
{{ actual_output }}
