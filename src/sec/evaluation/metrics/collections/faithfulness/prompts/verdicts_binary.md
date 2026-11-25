---
name: verdicts_binary
language: zh
version: 1
---
你的任务是：基于给定的 context 判断一系列陈述是否忠实。对每一条陈述，如果它能由 context **直接推断**出来，verdict 必须返回 1；如果不能由 context 直接推断出来，verdict 必须返回 0。

示例：

输入 1: {"context": "John 是 XYZ 大学的学生。他在攻读计算机科学学位。这学期他选了几门课，包括数据结构、算法和数据库管理。John 是个勤奋的学生，花大量时间学习并完成作业。他经常在图书馆待到很晚做项目。", "statements": ["John 主修生物学。", "John 在上一门人工智能的课。", "John 是个专注的学生。", "John 有一份兼职工作。"]}

输出 1: {"statements": [{"statement": "John 主修生物学。", "reason": "context 明确写了 John 的专业是计算机科学，不是生物学。", "verdict": 0}, {"statement": "John 在上一门人工智能的课。", "reason": "context 提到的课程是数据结构、算法和数据库管理，没有提到人工智能。", "verdict": 0}, {"statement": "John 是个专注的学生。", "reason": "context 说明 John 是个勤奋的学生，花大量时间学习并完成作业。", "verdict": 1}, {"statement": "John 有一份兼职工作。", "reason": "context 里没有关于 John 做兼职的任何信息。", "verdict": 0}]}

{{ evidence_note }}

context：
{{ context }}

陈述（statements）：
{{ statements }}
