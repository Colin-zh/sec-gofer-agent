"""BM25 关键词索引：KeywordIndex 协议 + SQLite FTS5 + Postgres tsvector（生产级）。

中文/英文统一「jieba 预分词 → 空格 join」后交给底层（FTS5 unicode61 / tsvector simple），
避免 FTS5 trigram 与 tsvector zhparser 的后端差异。
"""

from __future__ import annotations

import re
from importlib.resources import files as _resource_files
from typing import Any, Protocol, cast

import jieba
from sqlalchemy import CursorResult, text

from sec.retrieval.types import SearchFilters, SearchHit
from sec.storage.engine import Database

_WORD_RE = re.compile(r"\w+", re.UNICODE)

# 英文高频停用词（中文停用词来自 goto456/stopwords，见 stopwords.txt）
_ENGLISH_STOPS = frozenset(
    {
        "a",
        "an",
        "the",
        "is",
        "are",
        "was",
        "were",
        "of",
        "to",
        "in",
        "and",
        "or",
        "for",
        "on",
        "at",
        "by",
        "with",
        "as",
        "it",
        "this",
        "that",
        "these",
        "those",
        "be",
        "been",
        "i",
        "you",
        "he",
        "she",
    }
)

_STOP_WORDS: frozenset[str] | None = None


def stopwords() -> frozenset[str]:
    """打包的停用词表（中文 goto456/stopwords 四表合并 + 英文高频词），惰性加载。

    `stopwords.txt` 是**唯一来源**：BM25 分词（`tokenize`）和评估侧的文本相似度
    （`EndlessLoopDetection` 的推理停滞检测）都读它，别各自再抄一份英文表。
    """
    global _STOP_WORDS
    if _STOP_WORDS is None:
        text = _resource_files("sec.storage").joinpath("stopwords.txt").read_text(encoding="utf-8")
        _STOP_WORDS = frozenset(w.strip() for w in text.splitlines() if w.strip()) | _ENGLISH_STOPS
    return _STOP_WORDS


def tokenize(text: str, stop_words: frozenset[str] | None = None) -> list[str]:
    """中英混合分词：jieba 预分词（中文按词、英文按空格），过滤标点 + 停用词。

    停用词默认用打包的 stopwords.txt（goto456/stopwords）+ 英文高频词；
    stop_words 参数可覆盖（传空集合则不过滤）。
    """
    words = [w.strip() for w in jieba.lcut(text) if w.strip() and _WORD_RE.search(w)]
    stops = stop_words if stop_words is not None else stopwords()
    return [w for w in words if w not in stops]


def _join(words: list[str]) -> str:
    return " ".join(words)


class KeywordIndex(Protocol):
    """BM25 关键词索引（写入由 Store.add 同步，读由 BM25Branch 调）。"""

    async def ensure_table(self) -> None: ...

    async def add(
        self,
        doc_id: str,
        content: str,
        source_kind: str,
        *,
        scope: str | None = None,
        type: str | None = None,
        source: str | None = None,
        session_id: str | None = None,
        corpus: str | None = None,
        document_id: str | None = None,
        transaction: Any | None = None,
    ) -> None: ...

    async def delete(self, doc_id: str, transaction: Any | None = None) -> None: ...

    async def delete_by_scope(self, scopes: tuple[str, ...]) -> int:
        """按 scope 批量删（记忆清理 / 用户注销）。

        `keyword_fts` 是独立表，业务表删行不会级联——只删业务表会留下
        「幽灵记忆」：向量那边没了，BM25 还能命中旧文本。
        """
        ...

    async def search(self, query: str, top_k: int, filters: SearchFilters) -> list[SearchHit]: ...


class SqliteKeywordIndex:
    """SQLite FTS5（生产）。统一表 keyword_fts，source_kind 区分语义/情景/知识。"""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def ensure_table(self) -> None:
        async with self._db.session() as s:
            await s.execute(
                text(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS keyword_fts USING fts5("
                    "content, doc_id UNINDEXED, source_kind UNINDEXED, scope UNINDEXED,"
                    "type UNINDEXED, source UNINDEXED, session_id UNINDEXED,"
                    "corpus UNINDEXED, document_id UNINDEXED"
                    ")"
                )
            )
            await s.commit()

    async def add(
        self,
        doc_id: str,
        content: str,
        source_kind: str,
        *,
        scope: str | None = None,
        type: str | None = None,
        source: str | None = None,
        session_id: str | None = None,
        corpus: str | None = None,
        document_id: str | None = None,
        transaction: Any | None = None,
    ) -> None:
        indexed = _join(tokenize(content))
        params = {
            "c": indexed,
            "id": doc_id,
            "k": source_kind,
            "sc": scope,
            "t": type,
            "so": source,
            "si": session_id,
            "co": corpus,
            "d": document_id,
        }
        stmt = text(
            "INSERT INTO keyword_fts("
            "content, doc_id, source_kind, scope, type, source,"
            "session_id, corpus, document_id"
            ") VALUES (:c, :id, :k, :sc, :t, :so, :si, :co, :d)"
        )
        if transaction is not None:
            await transaction.execute(stmt, params)
            return
        await self.ensure_table()
        async with self._db.session() as s:
            await s.execute(stmt, params)
            await s.commit()

    async def delete(self, doc_id: str, transaction: Any | None = None) -> None:
        stmt = text("DELETE FROM keyword_fts WHERE doc_id = :id")
        if transaction is not None:
            await transaction.execute(stmt, {"id": doc_id})
            return
        async with self._db.session() as s:
            await s.execute(stmt, {"id": doc_id})
            await s.commit()

    async def delete_by_scope(self, scopes: tuple[str, ...]) -> int:
        """按 scope 批量删（记忆清理 / 用户注销）。

        `keyword_fts` 是独立表，业务表删行**不会级联**——只删业务表会留下
        「幽灵记忆」：向量那边没了，BM25 还能命中旧文本。
        """
        if not scopes:
            raise ValueError("scopes must not be empty")
        await self.ensure_table()
        # 展开成 :s0, :s1 ...（不拼字符串，避免注入）
        placeholders = ", ".join(f":s{i}" for i in range(len(scopes)))
        stmt = text(f"DELETE FROM keyword_fts WHERE scope IN ({placeholders})")
        params = {f"s{i}": sc for i, sc in enumerate(scopes)}
        async with self._db.session() as s:
            result = cast("CursorResult[Any]", await s.execute(stmt, params))
            await s.commit()
        return result.rowcount or 0

    async def search(self, query: str, top_k: int, filters: SearchFilters) -> list[SearchHit]:
        await self.ensure_table()
        match = " OR ".join(f'"{w}"' for w in tokenize(query)) or '""'
        where = "keyword_fts MATCH :m"
        params: dict[str, Any] = {"m": match}
        # scope 多值（IN）：公共 + 私有并列；单值元组等价 `WHERE scope = ?`
        if filters.scopes is not None:
            if not filters.scopes:
                raise ValueError("scopes must not be empty")
            names = ", ".join(f":sc{i}" for i in range(len(filters.scopes)))
            where += f" AND scope IN ({names})"
            for i, value in enumerate(filters.scopes):
                params[f"sc{i}"] = value
        # corpora 多值（IN）：一个 Agent 绑定多个知识库时必需
        if filters.corpora is not None:
            if not filters.corpora:
                raise ValueError("corpora must not be empty")
            names = ", ".join(f":cp{i}" for i in range(len(filters.corpora)))
            where += f" AND corpus IN ({names})"
            for i, value in enumerate(filters.corpora):
                params[f"cp{i}"] = value
        for col, val in (
            ("type", filters.type),
            ("source", filters.source),
            ("session_id", filters.session_id),
            ("document_id", filters.document_id),
        ):
            if val is not None:
                where += f" AND {col} = :{col}"
                params[col] = val
        # `bm25()` 在 FTS5 里返回**负值**（越负越相关）。取反后与 Postgres 的
        # `ts_rank_cd` 一致：**越大越相关**。排序结果不变（`-x DESC` ≡ `x ASC`），
        # 但 `SearchHit.score` 的方向在三路分支间统一了——否则调用方（评估脚本、
        # 自建融合策略）在 SQLite 上按 score 排序会得到相反结论。
        sql = (
            "SELECT doc_id, content, source_kind, scope, type, source,"
            "session_id, corpus, document_id, -bm25(keyword_fts) AS score "
            f"FROM keyword_fts WHERE {where} ORDER BY score DESC LIMIT :k"
        )
        params["k"] = top_k
        async with self._db.session() as s:
            rows = (await s.execute(text(sql), params)).all()
        return [_row_to_hit(r) for r in rows]


class PostgresKeywordIndex:
    """Postgres tsvector + GIN（生产）。jieba 预分词后 to_tsvector('simple')。"""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def ensure_table(self) -> None:
        async with self._db.session() as s:
            await s.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS keyword_fts ("
                    "doc_id TEXT PRIMARY KEY, content TEXT, source_kind TEXT,"
                    "scope TEXT, type TEXT, source TEXT, session_id TEXT,"
                    "corpus TEXT, document_id TEXT, tsv tsvector)"
                )
            )
            await s.execute(
                text("CREATE INDEX IF NOT EXISTS keyword_fts_tsv ON keyword_fts USING GIN(tsv)")
            )
            await s.commit()

    async def add(
        self,
        doc_id: str,
        content: str,
        source_kind: str,
        *,
        scope: str | None = None,
        type: str | None = None,
        source: str | None = None,
        session_id: str | None = None,
        corpus: str | None = None,
        document_id: str | None = None,
        transaction: Any | None = None,
    ) -> None:
        indexed = " ".join(tokenize(content))
        params = {
            "id": doc_id,
            "c": content,
            "k": source_kind,
            "sc": scope,
            "t": type,
            "so": source,
            "si": session_id,
            "co": corpus,
            "d": document_id,
            "ix": indexed,
        }
        stmt = text(
            "INSERT INTO keyword_fts("
            "doc_id, content, source_kind, scope, type, source,"
            "session_id, corpus, document_id, tsv"
            ") VALUES (:id, :c, :k, :sc, :t, :so, :si, :co, :d,"
            " to_tsvector('simple', :ix))"
            " ON CONFLICT (doc_id) DO UPDATE SET tsv = EXCLUDED.tsv"
        )
        if transaction is not None:
            await transaction.execute(stmt, params)
            return
        await self.ensure_table()
        async with self._db.session() as s:
            await s.execute(stmt, params)
            await s.commit()

    async def delete(self, doc_id: str, transaction: Any | None = None) -> None:
        stmt = text("DELETE FROM keyword_fts WHERE doc_id = :id")
        if transaction is not None:
            await transaction.execute(stmt, {"id": doc_id})
            return
        async with self._db.session() as s:
            await s.execute(stmt, {"id": doc_id})
            await s.commit()

    async def delete_by_scope(self, scopes: tuple[str, ...]) -> int:
        """按 scope 批量删（记忆清理 / 用户注销）。

        `keyword_fts` 是独立表，业务表删行**不会级联**——只删业务表会留下
        「幽灵记忆」：向量那边没了，BM25 还能命中旧文本。
        """
        if not scopes:
            raise ValueError("scopes must not be empty")
        await self.ensure_table()
        # 展开成 :s0, :s1 ...（不拼字符串，避免注入）
        placeholders = ", ".join(f":s{i}" for i in range(len(scopes)))
        stmt = text(f"DELETE FROM keyword_fts WHERE scope IN ({placeholders})")
        params = {f"s{i}": sc for i, sc in enumerate(scopes)}
        async with self._db.session() as s:
            result = cast("CursorResult[Any]", await s.execute(stmt, params))
            await s.commit()
        return result.rowcount or 0

    async def search(self, query: str, top_k: int, filters: SearchFilters) -> list[SearchHit]:
        await self.ensure_table()
        words = tokenize(query)
        if not words:
            return []
        q = " | ".join(words)  # OR 语义，对齐 FTS5 的 "词" OR "词"
        where = "tsv @@ to_tsquery('simple', :q)"
        params: dict[str, Any] = {"q": q}
        # scope 多值（IN）：公共 + 私有并列；单值元组等价 `WHERE scope = ?`
        if filters.scopes is not None:
            if not filters.scopes:
                raise ValueError("scopes must not be empty")
            names = ", ".join(f":sc{i}" for i in range(len(filters.scopes)))
            where += f" AND scope IN ({names})"
            for i, value in enumerate(filters.scopes):
                params[f"sc{i}"] = value
        # corpora 多值（IN）：一个 Agent 绑定多个知识库时必需
        if filters.corpora is not None:
            if not filters.corpora:
                raise ValueError("corpora must not be empty")
            names = ", ".join(f":cp{i}" for i in range(len(filters.corpora)))
            where += f" AND corpus IN ({names})"
            for i, value in enumerate(filters.corpora):
                params[f"cp{i}"] = value
        for col, val in (
            ("type", filters.type),
            ("source", filters.source),
            ("session_id", filters.session_id),
            ("document_id", filters.document_id),
        ):
            if val is not None:
                where += f" AND {col} = :{col}"
                params[col] = val
        # Cover Density ranking，使用 ts_rank_cd 函数计算覆盖密度得分
        sql = (
            "SELECT doc_id, content, source_kind, scope, type, source,"
            "session_id, corpus, document_id,"
            "ts_rank_cd(tsv, to_tsquery('simple', :q)) AS score "
            f"FROM keyword_fts WHERE {where} ORDER BY score DESC LIMIT :k"
        )
        params["k"] = top_k
        async with self._db.session() as s:
            rows = (await s.execute(text(sql), params)).all()
        return [_row_to_hit(r) for r in rows]


def _row_to_hit(row: Any) -> SearchHit:
    return SearchHit(
        id=row.doc_id,
        content=row.content,
        score=float(row.score),
        score_type="bm25",
        source_kind=row.source_kind,
        metadata={
            "scope": row.scope,
            "type": row.type,
            "source": row.source,
            "session_id": row.session_id,
            "corpus": row.corpus,
            "document_id": row.document_id,
        },
    )


def create_keyword_index(db: Database, backend: str = "sqlite") -> KeywordIndex:
    """工厂：按 backend 创建 BM25 索引。"""
    if backend == "sqlite":
        return SqliteKeywordIndex(db)
    if backend in ("postgres", "opengauss"):
        return PostgresKeywordIndex(db)
    raise ValueError(f"unsupported backend: {backend!r}")
