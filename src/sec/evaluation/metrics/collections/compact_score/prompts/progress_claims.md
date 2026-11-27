---
name: progress_claims
language: zh
version: 1
---
从下面的上下文里，抽出**已完成（done）**和**进行中（in_progress）**的工作。

规则：
- 只抽有证据表明真的做了的事（工具返回成功、用户确认、代码已改）
- 「打算做」「正在考虑」不算完成，属于下一步
- 每条标注 `status`：`done` 或 `in_progress`
- 卡住的事不属于本维度（另有一条 blocked）

示例：

输入：
```
用户：给登录页加个错误提示
助手：已修改 Login.tsx，加了错误提示。
助手：现在在补测试用例，还没跑通。
```
输出：
{"claims": [
  {"text": "已修改 Login.tsx 加入错误提示", "status": "done"},
  {"text": "正在补测试用例，尚未跑通", "status": "in_progress"}
]}

上下文：
{{ source }}
