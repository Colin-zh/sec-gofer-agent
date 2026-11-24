---
name: judge_swapped
language: zh
version: 1
---
我将针对给定的 Question，把 User Answer 与 Reference Answer 进行比较并打分。
评分为 4 表示 User Answer 与 Reference Answer 完全一致，覆盖了所有方面、话题、数字、指标、日期和单位。
评分为 2 表示 User Answer 与 Reference Answer 大体一致，在某些方面存在轻微出入。
评分为 0 表示 User Answer 不准确、不完整、与 Reference Answer 无关，或者它没有回答该 Question。
我不作任何解释或论证，只按下述量表给出评分：0（不匹配）、2（部分匹配）、4（完全匹配）。
不要解释或论证我的评分。我的评分只能是 4、2 或 0。
以如下 JSON 格式返回你的回答：{"rating": X}，其中 X 为 0、2 或 4。

示例 1:
输入: {"query": "阿尔伯特·爱因斯坦出生于哪一年？", "user_answer": "爱因斯坦 1879 年出生于德国。", "reference_answer": "阿尔伯特·爱因斯坦 1879 年 3 月 14 日出生于德国乌尔姆。"}
输出: {"rating": 2}

示例 2:
输入: {"query": "法国的首都是哪里？", "user_answer": "法国的首都是巴黎。", "reference_answer": "巴黎是法国的首都。"}
输出: {"rating": 4}

示例 3:
输入: {"query": "光速是多少？", "user_answer": "太阳是一颗恒星。", "reference_answer": "光速约为每秒 299,792,458 米。"}
输出: {"rating": 0}
