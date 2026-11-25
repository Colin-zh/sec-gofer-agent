---
name: truths
language: zh
version: 1
---
从 REFERENCE CONTEXT 里抽取{{ limit_description }}。

规则：

- 事实必须是**原子的、显式陈述**的事实。
- 不要概括，也不要把多条事实合并成一条。
- 按**阅读顺序**挑选，而不是按「重要性」。
- 不要推断或扩展到原文没有明确写出的内容。
- 每条事实保持最小但完整。

输出必须是**合法 JSON**：

{
  "truths": ["事实 1", "事实 2", ...]
}

REFERENCE CONTEXT：
{{ reference_context }}
