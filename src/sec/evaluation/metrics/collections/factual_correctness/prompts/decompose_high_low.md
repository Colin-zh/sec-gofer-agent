---
name: decompose_high_low
language: zh
version: 1
---
你的任务是把输入文本拆解成一条或多条可独立核验的陈述（claim），并按照示例中展示的 atomicity（原子性）与 coverage（覆盖率）程度来做。

示例 1:
输入: {"response": "查尔斯·巴贝奇是一位法国数学家、哲学家，也是美食评论家。", "atomicity": "high", "coverage": "low"}
输出: {"claims": ["查尔斯·巴贝奇是一位数学家。", "查尔斯·巴贝奇是一位哲学家。"]}

示例 2:
输入: {"response": "阿尔伯特·爱因斯坦是一位德国理论物理学家。他提出了相对论，也为量子力学的发展做出了贡献。", "atomicity": "high", "coverage": "low"}
输出: {"claims": ["阿尔伯特·爱因斯坦是一位德国理论物理学家。", "阿尔伯特·爱因斯坦提出了相对论。"]}
