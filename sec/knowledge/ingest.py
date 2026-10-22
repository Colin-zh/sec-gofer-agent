"""Format-specific extraction and source-neutral document chunking."""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_EXTRACTED_CHARACTERS = 20_000_000
SUPPORTED_EXTENSIONS = frozenset({".txt", ".csv", ".xlsx", ".parquet", ".pdf"})


class KnowledgeIngestionError(ValueError):
    """A document could not be safely extracted or chunked."""


@dataclass(frozen=True)
class DocumentSection:
    text: str
    location: str | None = None


@dataclass(frozen=True)
class DocumentChunk:
    text: str
    index: int
    location: str | None = None


def extract_document(filename: str, content: bytes) -> tuple[DocumentSection, ...]:
    """Extract text from a supported upload without writing the input file."""
    suffix = Path(filename).suffix.casefold()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise KnowledgeIngestionError(f"unsupported knowledge file type: {suffix or '(none)'}")
    if not content:
        raise KnowledgeIngestionError("knowledge file is empty")
    if len(content) > MAX_UPLOAD_BYTES:
        raise KnowledgeIngestionError("knowledge file exceeds the 50 MiB upload limit")

    if suffix == ".txt":
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise KnowledgeIngestionError("TXT files must use UTF-8 encoding") from exc
        sections = (DocumentSection(text),)
    elif suffix == ".csv":
        sections = _extract_csv(content)
    elif suffix == ".xlsx":
        sections = _extract_xlsx(content)
    elif suffix == ".parquet":
        sections = _extract_parquet(content)
    else:
        sections = _extract_pdf(content)

    total = sum(len(section.text) for section in sections)
    if total > MAX_EXTRACTED_CHARACTERS:
        raise KnowledgeIngestionError("extracted text exceeds the 20 million character limit")
    normalized = tuple(
        DocumentSection(_normalize_text(section.text), section.location)
        for section in sections
        if section.text.strip()
    )
    if not normalized:
        raise KnowledgeIngestionError("no searchable text was extracted from the file")
    return normalized


def chunk_sections(
    sections: Sequence[DocumentSection],
    *,
    max_characters: int = 4000,
    overlap_characters: int = 200,
    max_tokens: int | None = None,
) -> tuple[DocumentChunk, ...]:
    """Split extracted sections while retaining page, sheet, and row locations.

    当提供 ``max_tokens`` 时，按嵌入模型的输入 token 上限保守切分：以最坏情况
    1 字符 ≈ 1 token（中文等）估算，并预留 [CLS]/[SEP] 两个特殊 token，确保
    每个切片都能被该模型直接嵌入而不会被服务端拒绝。
    """
    if max_tokens is not None:
        if not isinstance(max_tokens, int) or isinstance(max_tokens, bool) or max_tokens < 1:
            raise ValueError("max_tokens must be at least 1")
        max_characters = max(1, max_tokens - 2)
        overlap_characters = min(overlap_characters, max_characters - 1)
    if max_characters < 1 or overlap_characters < 0 or overlap_characters >= max_characters:
        raise ValueError("chunk size must be positive and overlap smaller than chunk size")
    chunks: list[DocumentChunk] = []
    for section in sections:
        text = section.text.strip()
        if not text:
            continue
        start = 0
        while start < len(text):
            end = min(start + max_characters, len(text))
            if end < len(text):
                boundary = text.rfind("\n", start + max_characters // 2, end)
                if boundary > start:
                    end = boundary
            chunk_text = text[start:end].strip()
            if chunk_text:
                chunks.append(DocumentChunk(chunk_text, len(chunks), section.location))
            if end == len(text):
                break
            start = max(start + 1, end - overlap_characters)
    return tuple(chunks)


def _extract_csv(content: bytes) -> tuple[DocumentSection, ...]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise KnowledgeIngestionError("CSV files must use UTF-8 encoding") from exc
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return ()
    header = rows[0]
    sections = []
    for first in range(1, len(rows), 40):
        batch = rows[first:first + 40]
        rendered = _render_table(header, batch)
        sections.append(DocumentSection(
            rendered,
            f"rows {first + 1}-{first + len(batch)}",
        ))
    return tuple(sections) if sections else (DocumentSection(_render_table(header, ())),)


def _extract_xlsx(content: bytes) -> tuple[DocumentSection, ...]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise KnowledgeIngestionError(
            "XLSX support requires the optional sec[knowledge] dependencies"
        ) from exc
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        sections = []
        for sheet in workbook.worksheets:
            rows = sheet.iter_rows(values_only=True)
            header = next(rows, ())
            batch: list[tuple[Any, ...]] = []
            start_row = 2
            for row_number, row in enumerate(rows, start=2):
                batch.append(row)
                if len(batch) == 40:
                    sections.append(DocumentSection(
                        _render_table(header, batch),
                        f"sheet {sheet.title}, rows {start_row}-{row_number}",
                    ))
                    batch = []
                    start_row = row_number + 1
            if batch:
                sections.append(DocumentSection(
                    _render_table(header, batch),
                    f"sheet {sheet.title}, rows {start_row}-{start_row + len(batch) - 1}",
                ))
            if not batch and len(header):
                sections.append(DocumentSection(
                    _render_table(header, ()),
                    f"sheet {sheet.title}",
                ))
        workbook.close()
    except Exception as exc:
        if isinstance(exc, KnowledgeIngestionError):
            raise
        raise KnowledgeIngestionError(f"could not read XLSX file: {type(exc).__name__}") from exc
    return tuple(sections)


def _extract_parquet(content: bytes) -> tuple[DocumentSection, ...]:
    try:
        import pyarrow.parquet as parquet
    except ImportError as exc:
        raise KnowledgeIngestionError(
            "Parquet support requires the optional sec[knowledge] dependencies"
        ) from exc
    try:
        file = parquet.ParquetFile(io.BytesIO(content))
        schema = file.schema_arrow
        columns = tuple(schema.names)
        sections = []
        first_row = 1
        for batch in file.iter_batches(batch_size=40):
            rows = batch.to_pylist()
            sections.append(DocumentSection(
                _render_table(
                    columns,
                    (tuple(row.get(column) for column in columns) for row in rows),
                ),
                f"rows {first_row}-{first_row + len(rows) - 1}",
            ))
            first_row += len(rows)
        if not sections:
            sections.append(DocumentSection(_render_table(columns, ()), "schema"))
    except Exception as exc:
        raise KnowledgeIngestionError(
            f"could not read Parquet file: {type(exc).__name__}"
        ) from exc
    return tuple(sections)


def _extract_pdf(content: bytes) -> tuple[DocumentSection, ...]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise KnowledgeIngestionError(
            "PDF support requires the optional sec[knowledge] dependencies"
        ) from exc
    try:
        reader = PdfReader(io.BytesIO(content), strict=True)
        if reader.is_encrypted:
            raise KnowledgeIngestionError("encrypted PDF files are not supported")
        return tuple(
            DocumentSection(page.extract_text() or "", f"page {index}")
            for index, page in enumerate(reader.pages, start=1)
        )
    except KnowledgeIngestionError:
        raise
    except Exception as exc:
        raise KnowledgeIngestionError(f"could not read PDF file: {type(exc).__name__}") from exc


def _render_table(
    header: Iterable[Any],
    rows: Iterable[Iterable[Any]],
) -> str:
    columns = tuple(str(value or f"column_{index + 1}") for index, value in enumerate(header))
    lines = ["Columns: " + " | ".join(columns)] if columns else []
    for row_number, row in enumerate(rows, start=1):
        cells = tuple(_render_value(value) for value in row)
        if columns:
            cells = cells[:len(columns)]
            lines.append(" | ".join(
                f"{columns[index]}: {value}"
                for index, value in enumerate(cells)
            ))
        else:
            lines.append(" | ".join(cells))
    return "\n".join(lines)


def _render_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value).replace("\n", " ").strip()


def _normalize_text(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n").replace("\r", "\n")).strip()
