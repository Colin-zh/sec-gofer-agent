---
name: sql-tuning
description: 优化慢查询：看执行计划 → 加索引
when_to_use: 查询超过 1 秒时
---
1. 先 EXPLAIN ANALYZE，找 seq scan。
2. 再看复合索引的列顺序（选择性高的在前）。
3. 最后考虑改写查询（避免 SELECT *、避免函数包裹索引列）。
