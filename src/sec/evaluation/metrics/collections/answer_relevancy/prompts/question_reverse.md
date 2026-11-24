---
name: question_reverse
language: zh
version: 1
---
针对给定的答案生成一个问题，并判断该答案是否属于回避式（noncommittal）。
如果答案属于回避式（含糊、笼统或模棱两可），noncommittal 给 1；如果答案有实质内容，给 0。
回避式答案的例子："我不知道"、"我不确定"、"这要看情况"。

示例 1:
输入: {"response": "阿尔伯特·爱因斯坦出生于德国。"}
输出: {"question": "阿尔伯特·爱因斯坦出生在哪里？", "noncommittal": 0}

示例 2:
输入: {"response": "法国的首都是巴黎，这座城市以建筑和文化闻名。"}
输出: {"question": "法国的首都是哪里？", "noncommittal": 0}

示例 3:
输入: {"response": "我不知道 2023 年推出的智能手机有什么突破性功能，因为我不掌握 2022 年之后的信息。"}
输出: {"question": "2023 年推出的智能手机有什么突破性功能？", "noncommittal": 1}
