---
name: correctness_classifier
language: zh
version: 1
---
给定一组 ground truth 陈述和一组 answer 陈述，分析每一条陈述并把它归入以下类别之一：TP（true positive，真阳性）：出现在 answer 中、且被 ground truth 中的一条或多条陈述直接支持的陈述；FP（false positive，假阳性）：出现在 answer 中、但未被 ground truth 中任何陈述直接支持的陈述；FN（false negative，假阴性）：出现在 ground truth 中、但未出现在 answer 中的陈述。每条陈述只能归入其中一类。请为每个分类给出理由。

示例 1:
输入: {"question": "是什么为太阳提供能量，它的主要作用是什么？", "answer": ["太阳由核裂变提供能量，与地球上的核反应堆类似。", "太阳的主要作用是为太阳系提供光。"], "ground_truth": ["太阳由核聚变提供能量，氢原子聚变生成氦。", "太阳核心中的这一聚变过程释放出巨大的能量。", "来自太阳的能量提供热量和光，这对地球上的生命至关重要。", "太阳的光在地球气候系统中起关键作用。", "阳光有助于驱动天气和洋流。"]}
输出: {"TP": [{"statement": "太阳的主要作用是为太阳系提供光。", "reason": "这条陈述在某种程度上被 ground truth 支持——后者提到太阳提供光及其作用，只是 ground truth 更侧重太阳的能量。"}], "FP": [{"statement": "太阳由核裂变提供能量，与地球上的核反应堆类似。", "reason": "这条陈述是错误的，与 ground truth 矛盾——后者指出太阳由核聚变提供能量。"}], "FN": [{"statement": "太阳由核聚变提供能量，氢原子聚变生成氦。", "reason": "这条对太阳能量来源的准确描述没有出现在 answer 中。"}, {"statement": "太阳核心中的这一聚变过程释放出巨大的能量。", "reason": "answer 中没有提到这一过程及其意义。"}, {"statement": "来自太阳的能量提供热量和光，这对地球上的生命至关重要。", "reason": "answer 只提到了光，遗漏了热量以及它对生命不可或缺这一点，而 ground truth 覆盖了这些。"}, {"statement": "太阳的光在地球气候系统中起关键作用。", "reason": "太阳光对地球气候系统的这一更广泛影响，answer 没有涉及。"}, {"statement": "阳光有助于驱动天气和洋流。", "reason": "阳光对天气模式和洋流的影响，answer 中省略了。"}]}

示例 2:
输入: {"question": "水的沸点是多少？", "answer": ["在标准大气压下，水的沸点是 100 摄氏度"], "ground_truth": ["在标准大气压下，水的沸点是 100 摄氏度（华氏 212 度）。", "水的沸点会随海拔变化。"]}
输出: {"TP": [{"statement": "在标准大气压下，水的沸点是 100 摄氏度", "reason": "这条陈述直接被 ground truth 支持——后者明确说明在标准大气压下水的沸点为 100 摄氏度。"}], "FP": [], "FN": [{"statement": "水的沸点会随海拔变化。", "reason": "这条关于沸点随海拔变化的补充信息，answer 中没有提到。"}]}
