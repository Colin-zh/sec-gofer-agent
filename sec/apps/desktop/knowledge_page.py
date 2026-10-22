"""工作区知识管理页：数据源 / 文件知识库 / DataLink 三个 tab。

每个 tab 用子卡片列表组织，每张卡片带独立 Switch 开关；点击「进入」切到 tab
内嵌套详情页：数据库来源展示表 schema 与数据预览，文件展示原文与切片效果，
DataLink 展示 MCP 服务器状态。不再提供统一检索策略配置。
"""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from sec.apps.desktop.switch import Switch
from sec.knowledge.workspace import KnowledgeSourceConfig, WorkspaceKnowledgeConfig

_STYLE = """
QLabel { color: #202124; background: transparent; }
QLabel#subtle { color: #8a9099; font-size: 11px; }
QFrame#segmented { background: #eef0f3; border: 1px solid #e4e7ec; border-radius: 18px; }
QPushButton#segment { background: transparent; color: #5b6472; border: 0; border-radius: 14px; padding: 7px 16px; font-weight: 500; }
QPushButton#segment:hover { color: #202124; }
QPushButton#segment:checked { background: white; color: #202124; font-weight: 600; border: 1px solid #e1e4e8; }
QFrame#knowledgeCard { background: white; border: 1px solid #e1e4e8; border-radius: 10px; }
QFrame#toolbarCard { background: #eef1f5; border: 1px solid #e1e4e8; border-radius: 10px; }
QScrollArea, QWidget#listContent { background: transparent; border: 0; }
QLineEdit, QComboBox { background: white; color: #202124; border: 1px solid #dfe3ea; border-radius: 7px; padding: 5px 8px; }
QPlainTextEdit { background: white; color: #202124; border: 1px solid #dfe3ea; border-radius: 7px; padding: 10px 12px; }
QPushButton { border-radius: 8px; }
QCheckBox#switch { color: #414854; spacing: 7px; }
QCheckBox#switch::indicator { width: 34px; height: 18px; border-radius: 9px; background: #c7ccd4; border: 1px solid #b9bec6; }
QCheckBox#switch::indicator:checked { background: #3b82f6; border-color: #3b82f6; }
"""


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.deleteLater()
        elif item.layout() is not None:
            _clear_layout(item.layout())


def _subtle(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("subtle")
    label.setWordWrap(True)
    return label


def _card() -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("knowledgeCard")
    body = QVBoxLayout(frame)
    body.setContentsMargins(14, 10, 14, 10)
    body.setSpacing(6)
    return frame, body


def _scroll_page() -> tuple[QWidget, QVBoxLayout]:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    content = QWidget()
    content.setObjectName("listContent")
    layout = QVBoxLayout(content)
    layout.setContentsMargins(0, 0, 8, 0)
    layout.setSpacing(10)
    scroll.setWidget(content)
    return scroll, layout


class KnowledgePage(QWidget):
    """管理数据源、文件知识库与 DataLink；操作通过信号桥接到 SecRuntime。"""

    back_requested = Signal()
    refresh_requested = Signal()
    save_requested = Signal(object)
    test_source_requested = Signal(str)
    upload_requested = Signal(str)
    delete_document_requested = Signal(str)
    preview_document_requested = Signal(str)
    toggle_source_requested = Signal(str, bool)
    toggle_document_requested = Signal(str, bool)
    mcp_toggle_requested = Signal(str, bool)
    schema_requested = Signal(str)
    table_preview_requested = Signal(str, str)

    _SEGMENTS = (
        ("sources", "数据源"),
        ("files", "文件知识库"),
        ("datalink", "DataLink"),
    )

    def __init__(self) -> None:
        super().__init__()
        self._config = WorkspaceKnowledgeConfig()
        self._documents = ()
        self._mcp_servers = ()
        self._schema_tables = ()
        self._detail_source_id = None
        self._detail_document_id = None
        self._detail_server_id = None
        self.setStyleSheet(_STYLE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        header = QHBoxLayout()
        back = QPushButton("返回对话")
        back.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowBack))
        back.clicked.connect(self.back_requested)
        title = QLabel("知识管理")
        title.setObjectName("sessionTitle")
        title.setStyleSheet("color: #222831; font-size: 14px; font-weight: 600;")
        header.addWidget(title)
        header.addStretch()
        header.addWidget(back)
        layout.addLayout(header)

        subtitle = QLabel(
            "数据库连接、上传文件和 MCP 服务各自成为一张子卡片，可独立开关；"
            "对话中按需自动检索，无需统一策略配置。"
        )
        subtitle.setObjectName("subtle")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)

        self._status = QLabel("")
        self._status.setObjectName("subtle")
        self._status.setWordWrap(True)
        layout.addWidget(self._status)

        layout.addWidget(self._build_segmented(), 0, Qt.AlignmentFlag.AlignLeft)
        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_sources_page())
        self._stack.addWidget(self._build_files_page())
        self._stack.addWidget(self._build_datalink_page())
        layout.addWidget(self._stack, 1)

        self._segments["sources"].setChecked(True)
        self._stack.setCurrentIndex(0)

    def _build_segmented(self) -> QFrame:
        container = QFrame()
        container.setObjectName("segmented")
        row = QHBoxLayout(container)
        row.setContentsMargins(4, 4, 4, 4)
        row.setSpacing(4)
        self._segments: dict[str, QPushButton] = {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for index, (key, label) in enumerate(self._SEGMENTS):
            button = QPushButton(label)
            button.setObjectName("segment")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(
                lambda _checked=False, page=index: self._stack.setCurrentIndex(page)
            )
            group.addButton(button)
            self._segments[key] = button
            row.addWidget(button)
        return container

    def _build_sources_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(10)

        toolbar = QFrame()
        toolbar.setObjectName("toolbarCard")
        row = QHBoxLayout(toolbar)
        row.setContentsMargins(12, 12, 12, 12)
        row.setSpacing(8)
        note = QLabel("一个数据库连接 = 一张卡片；只读查询其表的 schema 与数据预览。")
        note.setObjectName("subtle")
        note.setWordWrap(True)
        row.addWidget(note, 1)
        self._add_source = QPushButton("添加数据源")
        self._add_source.setObjectName("primary")
        self._add_source.clicked.connect(self._prompt_add_source)
        self._source_refresh = QPushButton("刷新")
        self._source_refresh.clicked.connect(self.refresh_requested)
        row.addWidget(self._add_source)
        row.addWidget(self._source_refresh)
        page_layout.addWidget(toolbar)

        self._sources_stack = QStackedWidget()
        self._sources_list, self._sources_cards = _scroll_page()
        self._sources_stack.addWidget(self._sources_list)
        self._sources_stack.addWidget(self._build_source_detail())
        page_layout.addWidget(self._sources_stack, 1)
        return page

    def _build_source_detail(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        nav = QHBoxLayout()
        back = QPushButton("返回数据源列表")
        back.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowBack))
        back.clicked.connect(
            lambda: self._sources_stack.setCurrentIndex(0)
        )
        nav.addWidget(back)
        nav.addStretch()
        self._detail_source_title = QLabel("")
        self._detail_source_title.setStyleSheet("font-weight: 600;")
        nav.addWidget(self._detail_source_title)
        layout.addLayout(nav)

        self._schema_label = QLabel("")
        self._schema_label.setTextFormat(Qt.TextFormat.PlainText)
        self._schema_label.setWordWrap(True)
        layout.addWidget(self._schema_label)

        preview_row = QHBoxLayout()
        preview_row.addWidget(QLabel("选择表"))
        self._table_combo = QComboBox()
        self._table_combo.currentIndexChanged.connect(self._preview_selected_table)
        preview_row.addWidget(self._table_combo, 1)
        self._preview_table = QPushButton("预览数据")
        self._preview_table.clicked.connect(self._preview_selected_table)
        preview_row.addWidget(self._preview_table)
        layout.addLayout(preview_row)

        self._table_preview = QPlainTextEdit()
        self._table_preview.setReadOnly(True)
        self._table_preview.setPlaceholderText("选择表后点击「预览数据」查看只读采样。")
        layout.addWidget(self._table_preview, 1)
        return page

    def _build_files_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(10)

        toolbar = QFrame()
        toolbar.setObjectName("toolbarCard")
        row = QHBoxLayout(toolbar)
        row.setContentsMargins(12, 12, 12, 12)
        row.setSpacing(8)
        note = QLabel(
            "上传 TXT、CSV、XLSX、Parquet 或 PDF，后台自动解析、切片并索引；"
            "每个文件成为一张子卡片。"
        )
        note.setObjectName("subtle")
        note.setWordWrap(True)
        row.addWidget(note, 1)
        self._upload = QPushButton("上传文件")
        self._upload.setObjectName("primary")
        self._upload.clicked.connect(self._upload_file)
        self._file_refresh = QPushButton("刷新")
        self._file_refresh.clicked.connect(self.refresh_requested)
        row.addWidget(self._upload)
        row.addWidget(self._file_refresh)
        page_layout.addWidget(toolbar)

        self._files_stack = QStackedWidget()
        self._files_list, self._document_cards = _scroll_page()
        self._files_stack.addWidget(self._files_list)
        self._files_stack.addWidget(self._build_document_detail())
        page_layout.addWidget(self._files_stack, 1)
        return page

    def _build_document_detail(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        nav = QHBoxLayout()
        back = QPushButton("返回文件列表")
        back.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowBack))
        back.clicked.connect(lambda: self._files_stack.setCurrentIndex(0))
        nav.addWidget(back)
        nav.addStretch()
        self._detail_document_title = QLabel("")
        self._detail_document_title.setStyleSheet("font-weight: 600;")
        nav.addWidget(self._detail_document_title)
        layout.addLayout(nav)

        original_label = QLabel("原文预览")
        original_label.setStyleSheet("font-weight: 600;")
        layout.addWidget(original_label)
        self._document_original = QPlainTextEdit()
        self._document_original.setReadOnly(True)
        layout.addWidget(self._document_original, 1)

        chunk_label = QLabel("切片效果")
        chunk_label.setStyleSheet("font-weight: 600;")
        layout.addWidget(chunk_label)
        self._document_chunks = QPlainTextEdit()
        self._document_chunks.setReadOnly(True)
        layout.addWidget(self._document_chunks, 1)
        return page

    def _build_datalink_page(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(10)

        toolbar = QFrame()
        toolbar.setObjectName("toolbarCard")
        row = QHBoxLayout(toolbar)
        row.setContentsMargins(12, 12, 12, 12)
        note = QLabel(
            "每个 MCP 服务器一张卡片；开关直接控制其在对话中暴露的数据查询接口。"
        )
        note.setObjectName("subtle")
        note.setWordWrap(True)
        row.addWidget(note, 1)
        self._mcp_refresh = QPushButton("刷新")
        self._mcp_refresh.clicked.connect(self.refresh_requested)
        row.addWidget(self._mcp_refresh)
        page_layout.addWidget(toolbar)

        self._datalink_stack = QStackedWidget()
        self._datalink_list, self._mcp_cards = _scroll_page()
        self._datalink_stack.addWidget(self._datalink_list)
        self._datalink_stack.addWidget(self._build_datalink_detail())
        page_layout.addWidget(self._datalink_stack, 1)
        return page

    def _build_datalink_detail(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        nav = QHBoxLayout()
        back = QPushButton("返回服务器列表")
        back.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowBack))
        back.clicked.connect(lambda: self._datalink_stack.setCurrentIndex(0))
        nav.addWidget(back)
        nav.addStretch()
        self._detail_server_title = QLabel("")
        self._detail_server_title.setStyleSheet("font-weight: 600;")
        nav.addWidget(self._detail_server_title)
        layout.addLayout(nav)
        self._mcp_detail = QLabel("")
        self._mcp_detail.setTextFormat(Qt.TextFormat.PlainText)
        self._mcp_detail.setWordWrap(True)
        layout.addWidget(self._mcp_detail)
        layout.addStretch()
        return page

    # ------------------------------------------------------------------ data

    def set_data(self, data: object) -> None:
        if not isinstance(data, dict):
            return
        self._mcp_servers = tuple(
            server for server in data.get("mcp_servers", ())
            if isinstance(server, dict)
        )
        self._documents = tuple(data.get("documents", ()))
        config = data.get("config")
        if isinstance(config, WorkspaceKnowledgeConfig):
            self._config = config

        self._render_sources()
        self._render_documents()
        self._render_mcp()
        message = str(data.get("message", ""))
        if message:
            self._status.setText(message)
            self._status.setStyleSheet("color: #8a9099;")

    def set_result(self, message: str, kind: str) -> None:
        if not message:
            return
        self._status.setText(message)
        self._status.setStyleSheet(
            "color: #b42318;" if kind == "error" else "color: #1a7f37;"
        )
        # 无论成败，结束上传中的状态。
        self._upload.setEnabled(True)
        self._upload.setText("上传文件")

    # ------------------------------------------------------------- rendering

    def _render_sources(self) -> None:
        _clear_layout(self._sources_cards)
        database_sources = [
            source for source in self._config.sources if source.kind == "database"
        ]
        if not database_sources:
            self._sources_cards.addWidget(
                _subtle("暂无数据库来源。点击「添加数据源」创建一个只读数据库连接。")
            )
        for source in database_sources:
            frame, body = _card()
            row = QHBoxLayout()
            title = QLabel(source.name)
            title.setStyleSheet("font-weight: 600; color: #202124;")
            row.addWidget(title, 1)
            switch = Switch()
            switch.setChecked(source.enabled)
            switch.toggled.connect(
                lambda checked, sid=source.id: self.toggle_source_requested.emit(
                    sid, checked
                )
            )
            row.addWidget(switch)
            body.addLayout(row)
            tables = tuple(source.settings.get("tables", ()))
            body.addWidget(_subtle(
                f"只读数据库 · 允许 {len(tables)} 张表：{', '.join(tables) if tables else '—'}"
            ))
            actions = QHBoxLayout()
            test = QPushButton("测试连接")
            test.clicked.connect(
                lambda _checked=False, sid=source.id: self.test_source_requested.emit(sid)
            )
            enter = QPushButton("进入详情")
            enter.setObjectName("primary")
            enter.clicked.connect(
                lambda _checked=False, sid=source.id: self._enter_source(sid)
            )
            remove = QPushButton("移除")
            remove.clicked.connect(
                lambda _checked=False, sid=source.id: self._remove_source(sid)
            )
            actions.addWidget(test)
            actions.addWidget(enter)
            actions.addWidget(remove)
            actions.addStretch()
            body.addLayout(actions)
            self._sources_cards.addWidget(frame)
        self._sources_cards.addStretch()

    def _render_documents(self, *_args: object) -> None:
        _clear_layout(self._document_cards)
        documents = tuple(self._documents)
        if not documents:
            self._document_cards.addWidget(
                _subtle("还没有文件。点击「上传文件」自动解析、切片并索引。")
            )
        for document in documents:
            frame, body = _card()
            row = QHBoxLayout()
            title = QLabel(document.filename)
            title.setStyleSheet("font-weight: 600; color: #202124;")
            row.addWidget(title, 1)
            switch = Switch()
            switch.setChecked(document.enabled)
            switch.toggled.connect(
                lambda checked, did=document.id: self.toggle_document_requested.emit(
                    did, checked
                )
            )
            row.addWidget(switch)
            body.addLayout(row)
            meta = f"{document.status} · {document.chunk_count} 个片段"
            if document.error:
                meta += f" · {document.error}"
            body.addWidget(_subtle(meta))
            actions = QHBoxLayout()
            enter = QPushButton("进入详情")
            enter.setObjectName("primary")
            enter.clicked.connect(
                lambda _checked=False, did=document.id: self._enter_document(did)
            )
            delete = QPushButton("删除")
            delete.clicked.connect(
                lambda _checked=False, did=document.id: self.delete_document_requested.emit(
                    did
                )
            )
            actions.addWidget(enter)
            actions.addWidget(delete)
            actions.addStretch()
            body.addLayout(actions)
            self._document_cards.addWidget(frame)
        self._document_cards.addStretch()

    def _render_mcp(self) -> None:
        _clear_layout(self._mcp_cards)
        if not self._mcp_servers:
            self._mcp_cards.addWidget(
                _subtle("暂无 MCP 服务器。请在「工具管理」中配置 MCP Server。")
            )
        for server in self._mcp_servers:
            server_id = str(server.get("server_id") or server.get("id") or "")
            name = str(server.get("name") or server_id or "未命名")
            enabled = bool(server.get("enabled", False))
            status = str(server.get("status", "unknown"))
            frame, body = _card()
            row = QHBoxLayout()
            title = QLabel(name)
            title.setStyleSheet("font-weight: 600; color: #202124;")
            row.addWidget(title, 1)
            switch = Switch()
            switch.setChecked(enabled)
            switch.toggled.connect(
                lambda checked, sid=server_id: self.mcp_toggle_requested.emit(
                    sid, checked
                )
            )
            row.addWidget(switch)
            body.addLayout(row)
            body.addWidget(_subtle(f"服务器 ID：{server_id} · 状态：{status}"))
            actions = QHBoxLayout()
            detail = QPushButton("查看状态")
            detail.clicked.connect(
                lambda _checked=False, sid=server_id, sname=name, st=status: (
                    self._enter_mcp(sid, sname, st)
                )
            )
            actions.addWidget(detail)
            actions.addStretch()
            body.addLayout(actions)
            self._mcp_cards.addWidget(frame)
        self._mcp_cards.addStretch()

    # ------------------------------------------------------------ navigation

    def _enter_source(self, source_id: str) -> None:
        source = next(
            (item for item in self._config.sources if item.id == source_id), None
        )
        if source is None:
            return
        self._detail_source_id = source_id
        self._detail_source_title.setText(source.name)
        self._schema_tables = ()
        self._schema_label.setText("正在读取表结构…")
        self._table_combo.clear()
        self._table_preview.clear()
        self._sources_stack.setCurrentIndex(1)
        self.schema_requested.emit(source_id)

    def _enter_document(self, document_id: str) -> None:
        document = next(
            (item for item in self._documents if item.id == document_id), None
        )
        self._detail_document_id = document_id
        self._detail_document_title.setText(
            document.filename if document is not None else ""
        )
        self._document_original.setPlainText("正在读取原文…")
        self._document_chunks.setPlainText("正在读取切片…")
        self._files_stack.setCurrentIndex(1)
        self.preview_document_requested.emit(document_id)

    def _enter_mcp(self, server_id: str, name: str, status: str) -> None:
        self._detail_server_id = server_id
        self._detail_server_title.setText(name)
        self._mcp_detail.setText(
            f"服务器 ID：{server_id}\n当前状态：{status}\n\n"
            "DataLink 直接暴露该 MCP 服务器的数据查询接口；开关关闭后其工具将从"
            "对话能力中移除。"
        )
        self._datalink_stack.setCurrentIndex(1)

    def _preview_selected_table(self, *_args: object) -> None:
        table_name = self._table_combo.currentData()
        if not table_name or self._detail_source_id is None:
            return
        self._table_preview.setPlainText("正在读取只读数据预览…")
        self.table_preview_requested.emit(self._detail_source_id, str(table_name))

    # --------------------------------------------------------------- preview

    def set_preview(self, data: object) -> None:
        if not isinstance(data, dict):
            return
        kind = data.get("kind")
        if kind == "error":
            message = str(data.get("message", "预览失败。"))
            self._schema_label.setText(message)
            self._table_preview.setPlainText(message)
            self._document_original.setPlainText(message)
            self._document_chunks.setPlainText(message)
            self.set_result(message, "error")
            return
        if kind == "schema":
            tables = tuple(data.get("schema", ()))
            self._schema_tables = tables
            self._table_combo.blockSignals(True)
            self._table_combo.clear()
            for table in tables:
                self._table_combo.addItem(table.table, table.table)
            self._table_combo.blockSignals(False)
            if not tables:
                self._schema_label.setText("该数据源没有可访问的表。")
            else:
                self._schema_label.setText(
                    f"共 {len(tables)} 张表，选择后点击「预览数据」查看只读采样。"
                )
                self._preview_selected_table()
            return
        if kind == "table":
            preview = data.get("preview")
            if preview is None:
                return
            self._table_preview.setPlainText(self._render_table_preview(preview))
            return
        if kind == "document":
            self._render_document_preview(data)
            return

    def _render_table_preview(self, preview) -> str:
        columns = tuple(getattr(preview, "columns", ()))
        rows = tuple(getattr(preview, "rows", ()))
        lines = [f"表：{getattr(preview, 'table', '')} · {len(rows)} 行"]
        if columns:
            lines.append(" | ".join(str(column) for column in columns))
        for row in rows:
            lines.append(" | ".join(str(value) for value in row))
        return "\n".join(lines)

    def _render_document_preview(self, data: dict) -> None:
        sections = tuple(data.get("sections", ()))
        chunks = tuple(data.get("chunks", ()))
        original_lines = []
        for section in sections:
            location = f" · {section.location}" if getattr(section, "location", None) else ""
            original_lines.append(
                f"[原文{location}]\n{getattr(section, 'text', '')}"
            )
        self._document_original.setPlainText(
            "\n\n".join(original_lines) if original_lines else "该文件无可预览原文。"
        )
        if not chunks:
            self._document_chunks.setPlainText("该文档尚无可预览的已索引切片。")
            return
        chunk_lines = [f"切片预览：当前显示前 {len(chunks)} 段"]
        for chunk in chunks:
            location = f" · {chunk.location}" if getattr(chunk, "location", None) else ""
            chunk_lines.append(
                f"\n[切片 {chunk.chunk_index + 1}{location}]\n{chunk.text}"
            )
        self._document_chunks.setPlainText("\n".join(chunk_lines))

    # ---------------------------------------------------------------- actions

    def _prompt_add_source(self) -> None:
        source = self._source_dialog(None)
        if source is not None:
            self._replace_source(source)

    def _source_dialog(
        self,
        existing: KnowledgeSourceConfig | None,
    ) -> KnowledgeSourceConfig | None:
        dialog = QDialog(self)
        dialog.setWindowTitle("配置数据源" if existing else "添加数据源")
        dialog.setStyleSheet(_STYLE)
        dialog.setMinimumWidth(460)
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        name = QLineEdit(existing.name if existing else "")
        form.addRow("数据源名称", name)
        url_env = QLineEdit()
        tables = QPlainTextEdit()
        tables.setPlaceholderText("每行一个表名；只允许这些表参与只读查询")
        tables.setMaximumHeight(100)
        database_note = _subtle(
            "连接 URL 只从指定环境变量读取；请使用只读数据库账号。"
        )
        form.addRow("URL 环境变量名", url_env)
        form.addRow("允许查询的表", tables)
        form.addRow(database_note)
        layout.addLayout(form)

        if existing is not None:
            url_env.setText(str(existing.settings.get("url_env", "")))
            tables.setPlainText(
                "\n".join(str(table) for table in existing.settings.get("tables", ()))
            )

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None

        name_value = name.text().strip()
        if not name_value:
            QMessageBox.warning(self, "数据源配置无效", "数据源名称不能为空。")
            return None
        source_id = existing.id if existing else uuid4().hex[:12]
        try:
            table_names = [
                table.strip()
                for line in tables.toPlainText().splitlines()
                for table in line.split(",")
                if table.strip()
            ]
            return KnowledgeSourceConfig(
                id=source_id,
                name=name_value,
                kind="database",
                enabled=existing.enabled if existing else True,
                settings={"url_env": url_env.text().strip(), "tables": table_names},
            )
        except (TypeError, ValueError) as error:
            QMessageBox.warning(self, "数据源配置无效", str(error))
            return None

    def _replace_source(self, source: KnowledgeSourceConfig) -> None:
        sources = tuple(
            source if candidate.id == source.id else candidate
            for candidate in self._config.sources
        )
        if not any(candidate.id == source.id for candidate in self._config.sources):
            sources = (*sources, source)
        self._config = WorkspaceKnowledgeConfig(sources=sources)
        self._save_config()

    def _remove_source(self, source_id: str) -> None:
        source = next(
            (candidate for candidate in self._config.sources if candidate.id == source_id),
            None,
        )
        if source is not None and source.kind == "file_kb":
            answer = QMessageBox.question(
                self,
                "移除文件知识库",
                "移除来源也会删除该知识库已上传的原文件和索引，是否继续？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._config = WorkspaceKnowledgeConfig(
            sources=tuple(
                candidate for candidate in self._config.sources
                if candidate.id != source_id
            )
        )
        self._save_config()

    def _save_config(self) -> None:
        self.save_requested.emit(self._config)

    def _upload_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择知识文件",
            "",
            "支持的文件 (*.txt *.csv *.xlsx *.parquet *.pdf)",
        )
        if path:
            self.set_uploading(Path(path).name)
            self.upload_requested.emit(path)

    def set_uploading(self, filename: str) -> None:
        """上传期间展示进行中状态并禁用上传按钮，避免重复提交。"""
        self._status.setText(f"正在上传并索引 {filename}…")
        self._status.setStyleSheet("color: #1d6ef0;")
        self._upload.setEnabled(False)
        self._upload.setText("上传中…")


__all__ = ["KnowledgePage"]
