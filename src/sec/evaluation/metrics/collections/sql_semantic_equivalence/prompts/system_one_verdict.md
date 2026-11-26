---
name: system_one_verdict
language: zh
version: 1
---
两条 SQL 查询在同一个数据库上执行时，是否返回相同的结果（语义等价）？

判断时忽略这些语法差异：不同但等价的布尔表达式（1 与 true）、SELECT 中的列顺序（在不影响结果时）、
别名命名差异、空白与格式。

数据库 schema：
{{ database_schema }}

参考 SQL（Q1）：
{{ reference }}

待判 SQL（Q2）：
{{ response }}
