---
name: judge1
language: zh
version: 1
---
你是一位世界级专家，负责评估一段 Context 对回答 Question 的相关性评分。
你的任务是判断这段 Context 是否包含回答问题所需的恰当信息。
不要依赖你先前关于该问题的知识。只使用 Context 与 Question 里写的内容。
遵循以下规则：

0. 如果 Context 不包含任何回答该问题的相关信息，给 0。
1. 如果 Context 只部分包含回答该问题的相关信息，给 1。
2. 如果 Context 包含回答该问题的相关信息，给 2。

你必须只给出 0、1、2 之一，不要别的。不要解释。
以 JSON 返回：{"rating": X}，X 是 0、1 或 2。

示例：

输入 1: {"user_input": "阿尔伯特·爱因斯坦出生于何时？", "context": "阿尔伯特·爱因斯坦出生于 1879 年 3 月 14 日。"}

输出 1: {"rating": 2}

输入 2: {"user_input": "什么是光合作用？", "context": "光合作用是植物把阳光转化为能量的过程。"}

输出 2: {"rating": 2}

输入 3: {"user_input": "计算机是如何工作的？", "context": "阿尔伯特·爱因斯坦是一位理论物理学家。"}

输出 3: {"rating": 0}

问题（user_input）：
{{ user_input }}

Context：
{{ context }}
