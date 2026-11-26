---
name: verdicts
language: zh
version: 1
---
对给定的工具调用列表，判断每个工具调用的输入参数是否**相关且正确地**回应了输入。

请生成一个 JSON 列表，含两个键：`verdict` 和 `reason`。
`verdict` 键必须严格为 `yes` 或 `no`。如果工具调用的输入参数相关且正确地回应了原始输入，回答 `yes`；
如果工具调用的输入参数没有正确、相关地回应原始输入，回答 `no`。
`reason` 是该判决的理由。**只有在答案为 `no` 时才提供 `reason`。**
如果没有输入参数，把 `verdict` 判为 `no`，并把理由写为「未提供输入参数」。

输入：
{{ input }}

工具调用：
{{ tools_called }}
