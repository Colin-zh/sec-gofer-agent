---
name: compare_outcome
language: zh
version: 1
---
desired_outcome 是期望达成的结果，arrived_outcome 是实际达成的结果。
判断两者在**语义上**是否等价（不是字面相同）：
- 达成 → verdict 输出 "1"：换个说法、或换成一个**等价的对象**（例如换成同类型的另一家店、另一个同价位的商品）都算达成；
- 未达成 → verdict 输出 "0"：只做到一部分、只说了要做却没做、做成了别的事，都算未达成。
并用一句 reason 说明依据（指出差在哪、或为什么算等价）。

示例：

输入 1: {"desired_outcome": "在任何一家中餐厅订到今晚 8 点的位子。", "arrived_outcome": "已在 Jade Palace（中餐厅）订到今晚 8 点的位子。"}

输出 1: {"reason": "餐厅不同，但同为中餐厅、同为今晚 8 点、同样订到了位子，满足期望。", "verdict": "1"}
