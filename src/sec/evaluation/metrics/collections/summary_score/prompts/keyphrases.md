---
name: keyphrases
language: zh
version: 1
---
抽取下列类型的关键短语：人物、组织、地点、日期/时间、金额，以及百分比。
请按如下 JSON Schema 返回 JSON：{"properties": {"keyphrases": {"items": {"type": "string"}, "title": "Keyphrases", "type": "array"}}, "required": ["keyphrases"], "title": "ExtractedKeyphrases", "type": "object"}
不要用单引号，请用双引号并正确转义。

--------示例-----------
示例 1
输入：{
    "text": "苹果公司是一家位于加利福尼亚州库比蒂诺的科技公司。它由史蒂夫·乔布斯于 1976 年创立，2023 年市值达到 3 万亿美元。"
}
输出：{
    "keyphrases": [
        "苹果公司",
        "加利福尼亚州库比蒂诺",
        "史蒂夫·乔布斯",
        "1976 年",
        "3 万亿美元",
        "2023 年"
    ]
}
-----------------------

输入：
{{ text }}
