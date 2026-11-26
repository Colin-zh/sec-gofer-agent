---
name: verdicts_deepeval
language: zh
version: 1
---
基于给定的 input 和 context，请生成一个 JSON 对象，逐条判断 context 里找到的**每条 statement** 是否与 input 相关。

先抽 statement：你应当先从 context 中抽出其中的 statement（context 里承载的高层信息），再为每条 statement 给出 verdict 以及可选的 reason。

`verdict` 必须严格是 `yes` 或 `no`，表示该 statement 是否与 input 相关。
只有在 verdict 为 `no` 时才提供 `reason`，并且必须引用该 statement 里**无关的部分**作为依据。

如果提供的 context 没有任何实际内容或 statement，那么：verdict 给 `"no"`、把 context 放进 `statement`、reason 给 `"在提供的 context 里没有找到任何 statement。"`

**
重要：只返回 JSON 格式。

示例 context: "爱因斯坦因发现光电效应获得诺贝尔奖。他在 1968 年获得诺贝尔奖。那里有一只猫。"
示例 input: "爱因斯坦有哪些成就？"

示例：
{
  "verdicts": [
    {
      "statement": "爱因斯坦因发现光电效应在 1968 年获得诺贝尔奖",
      "verdict": "yes"
    },
    {
      "statement": "那里有一只猫。",
      "reason": "检索上下文里出现了「那里有一只猫」这条信息，而它与爱因斯坦的成就毫无关系。",
      "verdict": "no"
    }
  ]
}
**

input：
{{ input }}

context：
{{ context }}
