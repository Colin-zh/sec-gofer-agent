---
name: sast-review
description: 静态应用安全审查清单（OWASP 角度）
when_to_use: 审查涉及鉴权、输入解析、SQL、文件路径、反序列化的代码时
---
按顺序过一遍，命中任何一条都要在报告里点名：

1. **注入**：SQL/命令/LDAP 拼接是否用了参数化；`eval` / `exec` / `subprocess(shell=True)` 的参数来源。
2. **路径穿越**：`os.path.join(user_input)` 之后是否做了 `resolve()` + 前缀校验。
3. **反序列化**：`pickle` / `yaml.load`（非 `safe_load`）/ `eval(json)` 的输入来源。
4. **鉴权**：新增接口有没有漏掉 `user_id` 归属校验（横向越权）。
5. **密钥**：硬编码 token / 密码；日志里是否打印了凭据。
6. **SSRF**：服务端用用户提供的 URL 发请求前，是否校验了 host 白名单。
