-- 首次创建数据库时执行（docker-entrypoint-initdb.d）。
-- `pgvector` 扩展必须在建 `semantic_memories` 表之前存在，否则 `vector` 类型不可用。
CREATE EXTENSION IF NOT EXISTS vector;
