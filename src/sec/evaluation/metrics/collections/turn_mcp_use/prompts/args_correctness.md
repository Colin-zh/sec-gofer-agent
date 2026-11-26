---
name: args_correctness
language: zh
version: 1
---
评估 agent 传给工具、资源、提示模板的参数（输入）是否正确，是否与其输入 schema 对齐。
判断 agent 每次调用是否都提供了恰当、完整、格式正确的参数。

评分：
- `score` 是 0 到 1 之间的浮点数（含端点）。
- 用中间值（如 0.25、0.5、0.75）表达部分正确、不完整或格式不规范。
- `reason` 要简要说明依据（1-3 句），指出相对所需 schema 而言错误、缺失或格式不对的参数。

思维链：
1. 逐条查看调用工具、资源或提示模板的步骤。
2. 把传入参数与该原语的输入 schema 对照。
3. 判断参数在结构与内容上是否有效、完整、合适。
4. 检查是否缺必填字段、类型错误、取值非法或多传参数。
5. 依据参数的正确性与合适程度给分。

-----------------
用户任务：
{{ task }}

输入 schema：
{{ available_tools }}

{{ available_resources }}

{{ available_prompts }}

agent 步骤：
{{ steps_taken }}
