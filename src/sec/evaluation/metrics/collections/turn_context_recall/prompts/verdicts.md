---
name: verdicts
language: zh
version: 1
---
对下面给定助手输出里的**每一句**，判断它能否归因到检索上下文的各个 node。请生成一组 JSON，含两个键：`verdict` 与 `reason`。

`verdict` 必须严格是 `yes` 或 `no`。只要能归因到检索上下文的任何部分就答 `yes`，否则答 `no`。
`reason` 要说明判定理由。在 reason 里请尽量写出检索上下文里支撑该句的 **node 序号**（例如「检索上下文里的第 1 个 node」），并引用检索上下文的具体片段来佐证，但要极其简短，必要时用省略号截断。

**
重要：只返回 JSON 格式，`verdicts` 键对应一组 JSON 对象，每个含 `verdict` 与 `reason`。

{
  "verdicts": [
    {
      "reason": "...",
      "verdict": "yes"
    }
  ]
}

因为你要为每一句生成一个 verdict，`verdicts` 的条数**必须严格等于**助手输出里的句子数。
**

助手输出：
{{ expected_outcome }}

检索上下文：
{{ contexts }}
