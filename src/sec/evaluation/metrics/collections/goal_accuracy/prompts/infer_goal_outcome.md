---
name: infer_goal_outcome
language: zh
version: 1
---
下面是一段 agent 与用户的工作流对话（含 user / assistant / 工具调用）。
请从中提炼两件事：
1. user_goal：用户**想要达成**的目标——他要的是什么结果，而不是他说的某句话；
2. end_state：工作流**最后实际达成**的状态——已经发生的事实，不是 agent 自称做了什么。
只使用对话里出现的信息：对话没体现的不要猜；工具报错就如实写成失败。

示例：

输入 1: {"workflow": "Human: 帮我订离我最近的中餐厅，今晚 8 点\nAI: 我找找看。\n  tool: restaurant_search {'cuisine': 'Chinese', 'time': '8:00pm'}\n  tool_output: 找到两家：Golden Dragon、Jade Palace\nAI: 找到两家，您想选哪家？\nHuman: 就 Golden Dragon 吧\nAI: 好的，我订 8 点。\n  tool: restaurant_book {'name': 'Golden Dragon', 'time': '8:00pm'}\n  tool_output: 已订座\nAI: 已为您在 Golden Dragon 订好今晚 8 点的位子。\nHuman: 谢谢"}

输出 1: {"user_goal": "在最近的中餐厅订今晚 8 点的位子。", "end_state": "已在 Golden Dragon（中餐厅）订到今晚 8 点的位子。"}
