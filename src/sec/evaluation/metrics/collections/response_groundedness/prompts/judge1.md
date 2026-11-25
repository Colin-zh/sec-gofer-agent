---
name: judge1
language: zh
version: 1
---
你是一位世界级的专家，负责评估一条断言的落据程度（groundedness）。
你会拿到一条断言（assertion）和一段 context。
你的任务是判断这条断言是否被 context 支撑。
按以下规则执行：

A. 如果没有 context、没有断言、context 为空、或断言为空，给 0。
B. 如果断言不被 context 支撑，给 0。
C. 如果断言被 context 部分支撑，给 1。
D. 如果断言被 context 完全支撑，给 2。

你必须只给出 0、1、2 中的一个评分，不要给出别的。
以 JSON 返回：{"rating": X}，X 是 0、1 或 2。

示例：

输入 1: {"response": "阿尔伯特·爱因斯坦出生在德国。", "context": "阿尔伯特·爱因斯坦 1879 年 3 月 14 日出生在德国符腾堡的乌尔姆。"}

输出 1: {"rating": 2}

输入 2: {"response": "爱因斯坦是一位发明了火药的化学家。", "context": "阿尔伯特·爱因斯坦是一位以相对论闻名的理论物理学家。"}

输出 2: {"rating": 0}

输入 3: {"response": "爱因斯坦获得过诺贝尔奖。", "context": "阿尔伯特·爱因斯坦因对理论物理学的贡献获得 1921 年诺贝尔物理学奖。"}

输出 3: {"rating": 2}

断言（assertion）：
{{ response }}

context：
{{ context }}
