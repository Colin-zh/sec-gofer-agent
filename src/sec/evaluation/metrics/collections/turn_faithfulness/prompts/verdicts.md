---
name: verdicts
language: zh
version: 1
---
对每一条 claim，判断它是被参考上下文**支撑**、**矛盾**、还是**没有涉及**。

定义：

- `yes` = 该 claim 至少被一条事实直接支撑。
- `no` = 该 claim 与至少一条事实直接矛盾。
- `borderline` = 上下文既不能确认也不能否定该 claim。

规则：

- 每条 claim 一个 verdict，顺序保持一致。
- 不要使用先验知识。
- 只使用给出的显式事实。
- `yes` 不需要 reason。
- `no` 或 `borderline` 必须给一句简短 reason，只引用或复述这些事实。
- 不要创造新的事实或解释。

输出必须是**合法 JSON**：

{
  "verdicts": [
    {
      "verdict": "yes"
    },
    {
      "verdict": "no",
      "reason": "<解释>"
    },
    {
      "verdict": "borderline",
      "reason": "<解释>"
    }
  ]
}

REFERENCE CONTEXT：
{{ reference_context }}

CLAIMS：
{{ claims }}
