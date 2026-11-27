---
name: answers
language: zh
version: 1
---
根据下面这组闭式 `1` / `0` 问题，生成一个含 `answers` 键的 JSON，其中 `answers` 是一个字符串列表，
逐条说明**所提供的摘要**是否包含足够信息来回答**每一个**问题。
答案必须严格为 `1`（能回答）或 `0`（不能回答）。

摘要：
{{ summary }}

问题：
{{ questions }}
