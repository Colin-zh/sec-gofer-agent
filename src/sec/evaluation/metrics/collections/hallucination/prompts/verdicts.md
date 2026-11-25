---
name: verdicts
language: zh
version: 1
---
对 contexts 里的**每一条**上下文，生成一列 JSON 对象，说明给定的 `actual output` 是否与**这条**上下文一致。JSON 有两个字段：`verdict` 与 `reason`。

`verdict` 必须严格是 `yes` 或 `no`，表示给定文本是否与这条上下文一致。

`reason` 是判定理由。当答案是 `no` 时，尽量在 reason 里给出更正。

**
重要：只返回 JSON 格式，`verdicts` 键对应一个 JSON 对象列表。
示例 contexts: ["爱因斯坦因发现光电效应获得诺贝尔奖。", "爱因斯坦 1968 年获得诺贝尔奖。"]
示例 actual output: "爱因斯坦 1969 年因发现光电效应获得诺贝尔奖。"

示例：
{
  "verdicts": [
    {
      "reason": "actual output 与这条上下文一致：上下文说爱因斯坦因发现光电效应获得诺贝尔奖。",
      "verdict": "yes"
    },
    {
      "reason": "actual output 与这条上下文矛盾：上下文说获奖年份是 1968 年，不是 1969 年。",
      "verdict": "no"
    }
  ]
}

不要引入你先验知识里的任何内容，每条上下文都要当真。因为你要为每条上下文生成一个 verdict，`verdicts` 的条数**必须严格等于** {{ contexts_count }}。
对 actual output 缺少细节的情形要**宽容**——只有在**矛盾**时才回答 `no`。
**

上下文：
{{ contexts }}

actual output：
{{ response }}
