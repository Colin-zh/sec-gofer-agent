"""Workspace knowledge configuration and document management UI."""

from __future__ import annotations

from uuid import uuid4

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QCheckBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStyle,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from sec.knowledge.workspace import KnowledgeSourceConfig, WorkspaceKnowledgeConfig


class KnowledgePage(QWidget):
    """Manage workspace knowledge sources, documents, and retrieval policy."""

    back_requested = Signal()
    refresh_requested = Signal()
    save_requested = Signal(object)
    test_source_requested = Signal(str)
    preview_source_requested = Signal(str, str)
    upload_requested = Signal(str, str)
    delete_document_requested = Signal(str)
    preview_document_requested = Signal(str)

    _SEGMENTS = (
        ("sources", "数据源"),
        ("files", "文件知识库"),
        ("policy", "检索策略"),
    )

    def __init__(self) -> None:
        super().__init__()
        self._config = WorkspaceKnowledgeConfig()
        self._mcp_servers: tuple[tuple[str, str], ...] = ()
        self._documents_data: tuple[object, ...] = ()
        self._retrieval_mode = "keyword"
        self.setStyleSheet(
            "QLabel { color: #202124; background: transparent; }"
            "QLabel#subtle { color: #8a9099; font-size: 11px; }"
            "QFrame#segmented { background: #eef0f3; border: 1px solid #e4e7ec;"
            "border-radius: 18px; }"
            "QPushButton#segment { background: transparent; color: #5b6472;"
            "border: 0; border-radius: 14px; padding: 7px 16px;"
            "font-weight: 500; }"
            "QPushButton#segment:hover { color: #202124; }"
            "QPushButton#segment:checked { background: white; color: #202124;"
            "font-weight: 600; border: 1px solid #e1e4e8; }"
            "QFrame#knowledgeCard { background: white; border: 1px solid #e1e4e8;"
            "border-radius: 10px; }"
            "QFrame#knowledgeForm { background: #eef1f5; border: 1px solid #e1e4e8;"
            "border-radius: 10px; }"
            "QListWidget { background: transparent; border: 0; outline: 0; }"
            "QListWidget::item { background: white; color: #303640;"
            "border: 1px solid #e1e4e8; border-radius: 8px;"
            "padding: 10px 12px; margin: 3px 1px; }"
            "QListWidget::item:selected { background: #edf2fa;"
            "border-color: #a8b8cf; color: #202124; }"
            "QScrollArea, QWidget#knowledgeScrollContent { background: transparent;"
            "border: 0; }"
            "QCheckBox { color: #414854; spacing: 7px; }"
            "QSpinBox { background: white; color: #202124; padding: 5px 8px;"
            "border: 1px solid #dfe3ea; border-radius: 7px; }"
            "QPushButton { border-radius: 8px; }"
        )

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

        subtitle = QLabel("管理工作区可检索的数据源、文件知识库和检索策略。")
        subtitle.setObjectName("subtle")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)

        self._status = QLabel("知识管理默认关闭。")
        self._status.setObjectName("subtle")
        self._status.setWordWrap(True)
        layout.addWidget(self._status)

        layout.addWidget(self._build_segmented(), 0, Qt.AlignmentFlag.AlignLeft)
        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_sources_page())
        self._stack.addWidget(self._build_files_page())
        self._stack.addWidget(self._build_policy_page())
        layout.addWidget(self._stack, 1)

        footer = QHBoxLayout()
        footer.addStretch()
        self._save = QPushButton("保存配置")
        self._save.setObjectName("primary")
        footer.addWidget(self._save)
        layout.addLayout(footer)

        self._add_source.clicked.connect(self._prompt_add_source)
        self._edit_source.clicked.connect(self._edit_selected_source)
        self._toggle_source.clicked.connect(self._toggle_selected_source)
        self._remove_source.clicked.connect(self._remove_selected_source)
        self._test_source.clicked.connect(self._test_selected_source)
        self._upload.clicked.connect(self._upload_file)
        self._delete_document.clicked.connect(self._delete_selected_document)
        self._refresh.clicked.connect(self.refresh_requested)
        self._save.clicked.connect(self._save_config)
        self._sources.currentRowChanged.connect(self._update_actions)
        self._documents.currentRowChanged.connect(self._update_actions)
        self._file_source.currentIndexChanged.connect(self._render_documents)
        self._preview_source.clicked.connect(self._preview_selected_source)
        self._preview_file.clicked.connect(self._preview_file_source)
        self._preview_document.clicked.connect(self._preview_selected_document)
        self._segments["sources"].setChecked(True)
        self._stack.setCurrentIndex(0)
        self._update_actions()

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
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(10)

        card = QFrame()
        card.setObjectName("knowledgeCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        heading = QLabel("第一步 · 创建并接入知识来源")
        heading.setStyleSheet("font-weight: 600;")
        card_layout.addWidget(heading)
        description = QLabel(
            "数据库使用只读表白名单，DataLink 复用 MCP Server；创建时配置访问方式，"
            "之后可测试连接并预览检索结果。"
        )
        description.setObjectName("subtle")
        description.setWordWrap(True)
        card_layout.addWidget(description)
        actions = QHBoxLayout()
        self._add_source = QPushButton("添加来源")
        self._edit_source = QPushButton("配置/编辑")
        self._toggle_source = QPushButton("启用/停用")
        self._remove_source = QPushButton("移除来源")
        self._test_source = QPushButton("测试连接")
        for button in (
            self._add_source,
            self._edit_source,
            self._toggle_source,
            self._remove_source,
            self._test_source,
        ):
            actions.addWidget(button)
        actions.addStretch()
        card_layout.addLayout(actions)
        self._sources = QListWidget()
        card_layout.addWidget(self._sources, 1)
        preview_row = QHBoxLayout()
        self._source_query = QLineEdit()
        self._source_query.setPlaceholderText(
            "输入检索词，预览数据库查询或 DataLink 返回内容"
        )
        self._preview_source = QPushButton("检索预览")
        preview_row.addWidget(self._source_query, 1)
        preview_row.addWidget(self._preview_source)
        card_layout.addLayout(preview_row)
        self._source_preview = QPlainTextEdit()
        self._source_preview.setReadOnly(True)
        self._source_preview.setPlaceholderText(
            "选择数据库或 DataLink 来源并输入检索词，预览命中结果。"
        )
        self._source_preview.setMaximumHeight(180)
        card_layout.addWidget(self._source_preview)
        layout.addWidget(card, 1)
        return page

    def _build_files_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        card = QFrame()
        card.setObjectName("knowledgeCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        heading = QLabel("第二步 · 上传、切片与索引预览")
        heading.setStyleSheet("font-weight: 600;")
        card_layout.addWidget(heading)
        description = QLabel(
            "支持 TXT、CSV、XLSX、Parquet 和 PDF。上传后查看实际切片，并用查询词"
            "对比向量/关键词检索结果。原件按当前存储模式保存在对象存储或工作区。"
        )
        description.setObjectName("subtle")
        description.setWordWrap(True)
        card_layout.addWidget(description)
        source_row = QHBoxLayout()
        source_row.addWidget(QLabel("文件知识库"))
        self._file_source = QComboBox()
        source_row.addWidget(self._file_source, 1)
        card_layout.addLayout(source_row)
        actions = QHBoxLayout()
        self._upload = QPushButton("上传文件")
        self._preview_document = QPushButton("查看切片")
        self._delete_document = QPushButton("删除文档")
        self._refresh = QPushButton("刷新")
        for button in (
            self._upload,
            self._preview_document,
            self._delete_document,
            self._refresh,
        ):
            actions.addWidget(button)
        actions.addStretch()
        card_layout.addLayout(actions)
        self._documents = QListWidget()
        card_layout.addWidget(self._documents, 1)
        preview_row = QHBoxLayout()
        self._file_query = QLineEdit()
        self._file_query.setPlaceholderText("输入问题或关键词，预览检索命中")
        self._preview_file = QPushButton("检索预览")
        preview_row.addWidget(self._file_query, 1)
        preview_row.addWidget(self._preview_file)
        card_layout.addLayout(preview_row)
        self._file_preview = QPlainTextEdit()
        self._file_preview.setReadOnly(True)
        self._file_preview.setPlaceholderText(
            "选择文件查看切片，或输入检索词预览向量检索结果。"
        )
        self._file_preview.setMaximumHeight(220)
        card_layout.addWidget(self._file_preview)
        layout.addWidget(card)
        return page

    def _build_policy_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(10)

        card = QFrame()
        card.setObjectName("knowledgeCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 14, 16, 14)
        heading = QLabel("第三步 · 工作区检索策略")
        heading.setStyleSheet("font-weight: 600;")
        card_layout.addWidget(heading)
        form = QFormLayout()
        self._enabled = QCheckBox("启用工作区知识检索")
        self._top_k = QSpinBox()
        self._top_k.setRange(1, 100)
        self._budget = QSpinBox()
        self._budget.setRange(128, 100_000)
        form.addRow("检索状态", self._enabled)
        form.addRow("最多返回结果数", self._top_k)
        form.addRow("证据 Token 预算", self._budget)
        card_layout.addLayout(form)
        self._retrieval_mode_label = QLabel("当前检索方式：关键词检索")
        self._retrieval_mode_label.setObjectName("subtle")
        card_layout.addWidget(self._retrieval_mode_label)
        self._chat_usage = QLabel(
            "第四步 · 保存启用后，对话 Agent 可调用 knowledge_search 获取证据并作为"
            "上下文；检索结果会附带来源引用。工作区关闭或来源停用时不会参与对话检索。"
        )
        self._chat_usage.setObjectName("subtle")
        self._chat_usage.setWordWrap(True)
        card_layout.addWidget(self._chat_usage)
        layout.addWidget(card)

        sync_card = QFrame()
        sync_card.setObjectName("knowledgeCard")
        sync_layout = QVBoxLayout(sync_card)
        sync_layout.setContentsMargins(16, 14, 16, 14)
        sync_title = QLabel("同步策略")
        sync_title.setStyleSheet("font-weight: 600;")
        sync_layout.addWidget(sync_title)
        sync_note = QLabel(
            "数据库和 DataLink 来源在检索时实时查询。文件知识库当前通过手动上传更新；"
            "目录监视和定时/后台同步尚未启用。"
        )
        sync_note.setObjectName("subtle")
        sync_note.setWordWrap(True)
        sync_layout.addWidget(sync_note)
        layout.addWidget(sync_card)
        layout.addStretch()
        return page

    def set_data(self, data: object) -> None:
        if not isinstance(data, dict):
            return
        mcp_servers = data.get("mcp_servers", ())
        self._mcp_servers = tuple(
            (str(server.get("id", "")), str(server.get("name", server.get("id", ""))))
            for server in mcp_servers
            if isinstance(server, dict)
        )
        self._documents_data = tuple(data.get("documents", ()))
        self._retrieval_mode = str(data.get("retrieval_mode", "keyword"))
        self._retrieval_mode_label.setText(
            "当前检索方式：" + (
                "关键词 + 向量混合检索"
                if self._retrieval_mode == "hybrid_vector"
                else "关键词检索"
            )
        )
        config = data.get("config")
        if isinstance(config, WorkspaceKnowledgeConfig):
            self._config = config
            self._enabled.setChecked(config.enabled)
            self._top_k.setValue(config.top_k)
            self._budget.setValue(config.token_budget)
            self._sources.clear()
            current_source_id = self._file_source.currentData()
            self._file_source.blockSignals(True)
            self._file_source.clear()
            source_status = data.get("source_status", {})
            for source in config.sources:
                status = (
                    source_status.get(source.id, "")
                    if isinstance(source_status, dict)
                    else ""
                )
                label = (
                    f"{source.name} · {source.kind} · "
                    f"{'启用' if source.enabled else '停用'}"
                )
                if status:
                    label += f" · {status}"
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, source.id)
                item.setData(Qt.ItemDataRole.UserRole + 1, source.kind)
                item.setData(Qt.ItemDataRole.UserRole + 2, source.enabled)
                self._sources.addItem(item)
                if source.kind == "file_kb":
                    self._file_source.addItem(source.name, source.id)
            if current_source_id is not None:
                index = self._file_source.findData(current_source_id)
                if index >= 0:
                    self._file_source.setCurrentIndex(index)
            self._file_source.blockSignals(False)

        self._render_documents()
        self._status.setText(str(data.get("message", "配置已加载。")))
        self._update_actions()

    def _render_documents(self, *_args: object) -> None:
        selected_source_id = self._file_source.currentData()
        self._documents.clear()
        for document in self._documents_data:
            if selected_source_id is not None and document.source_id != selected_source_id:
                continue
            label = (
                f"{document.filename} · {document.status} · "
                f"{document.chunk_count} 个片段"
            )
            if document.error:
                label += f" · {document.error}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, document.id)
            item.setData(Qt.ItemDataRole.UserRole + 1, document.source_id)
            self._documents.addItem(item)
        self._update_actions()

    def set_result(self, message: str, kind: str) -> None:
        self._status.setText(message)
        self._status.setStyleSheet(
            "color: #b42318;" if kind == "error" else "color: #8a9099;"
        )

    def _prompt_add_source(self) -> None:
        source = self._source_dialog()
        if source is None:
            return
        self._replace_source(source)

    def _edit_selected_source(self) -> None:
        item = self._sources.currentItem()
        if item is None:
            return
        source_id = str(item.data(Qt.ItemDataRole.UserRole))
        existing = next(
            (source for source in self._config.sources if source.id == source_id),
            None,
        )
        if existing is None:
            return
        source = self._source_dialog(existing)
        if source is not None:
            self._replace_source(source)

    def _source_dialog(
        self,
        existing: KnowledgeSourceConfig | None = None,
    ) -> KnowledgeSourceConfig | None:
        dialog = QDialog(self)
        dialog.setWindowTitle("配置知识来源" if existing else "添加知识来源")
        dialog.setMinimumWidth(460)
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        name = QLineEdit(existing.name if existing else "")
        kind = QComboBox()
        kind_options = (
            ("只读数据库", "database"),
            ("文件知识库", "file_kb"),
            ("DataLink（MCP）", "datalink"),
        )
        for label, kind_value in kind_options:
            kind.addItem(label, kind_value)
        if existing is not None:
            kind.setCurrentIndex(kind.findData(existing.kind))
            kind.setEnabled(False)
        form.addRow("知识库名称", name)
        form.addRow("知识库类型", kind)
        layout.addLayout(form)

        detail = QStackedWidget()
        database_page = QWidget()
        database_form = QFormLayout(database_page)
        url_env = QLineEdit()
        tables = QPlainTextEdit()
        tables.setPlaceholderText("每行一个表名；只允许这些表参与检索")
        tables.setMaximumHeight(100)
        database_note = QLabel(
            "连接 URL 只从指定环境变量读取；请使用只读数据库账号。"
        )
        database_note.setObjectName("subtle")
        database_note.setWordWrap(True)
        database_form.addRow("URL 环境变量名", url_env)
        database_form.addRow("允许检索的表", tables)
        database_form.addRow(database_note)
        detail.addWidget(database_page)

        file_page = QWidget()
        file_layout = QVBoxLayout(file_page)
        file_note = QLabel(
            "创建后在“文件与索引”页上传 TXT、CSV、XLSX、Parquet 或 PDF，"
            "再查看切片与检索预览。"
        )
        file_note.setObjectName("subtle")
        file_note.setWordWrap(True)
        file_layout.addWidget(file_note)
        detail.addWidget(file_page)

        datalink_page = QWidget()
        datalink_form = QFormLayout(datalink_page)
        mcp_server = QComboBox()
        for server_id, server_name in self._mcp_servers:
            mcp_server.addItem(f"{server_name} ({server_id})", server_id)
        if not self._mcp_servers:
            mcp_server.addItem("请先在工具管理中配置 MCP Server", "")
            mcp_server.setEnabled(False)
        datalink_form.addRow("MCP Server", mcp_server)
        detail.addWidget(datalink_page)

        if existing is not None:
            if existing.kind == "database":
                url_env.setText(str(existing.settings.get("url_env", "")))
                tables.setPlainText(
                    "\n".join(str(table) for table in existing.settings.get("tables", ()))
                )
            elif existing.kind == "datalink":
                server_index = mcp_server.findData(
                    existing.settings.get("mcp_server_id", "")
                )
                if server_index < 0:
                    mcp_server.addItem(
                        str(existing.settings.get("mcp_server_id", "")),
                        existing.settings.get("mcp_server_id", ""),
                    )
                    server_index = mcp_server.count() - 1
                mcp_server.setCurrentIndex(server_index)
        kind.currentIndexChanged.connect(detail.setCurrentIndex)
        detail.setCurrentIndex(kind.currentIndex())
        layout.addWidget(detail)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None

        name_value = name.text().strip()
        if not name_value:
            QMessageBox.warning(self, "来源配置无效", "知识库名称不能为空。")
            return None
        source_kind = str(kind.currentData())
        try:
            source_id = existing.id if existing else uuid4().hex[:12]
            if source_kind == "database":
                table_names = [
                    table.strip()
                    for line in tables.toPlainText().splitlines()
                    for table in line.split(",")
                    if table.strip()
                ]
                source = KnowledgeSourceConfig(
                    id=source_id,
                    name=name_value,
                    kind="database",
                    enabled=existing.enabled if existing else True,
                    settings={"url_env": url_env.text().strip(), "tables": table_names},
                )
            elif source_kind == "file_kb":
                source = KnowledgeSourceConfig(
                    id=source_id,
                    name=name_value,
                    kind="file_kb",
                    enabled=existing.enabled if existing else True,
                    settings=dict(existing.settings) if existing else {},
                )
            else:
                server_id = str(mcp_server.currentData() or "")
                if not server_id:
                    QMessageBox.warning(
                        self,
                        "无法添加 DataLink",
                        "请先在工具管理中配置并启用 MCP 服务。",
                    )
                    return
                source = KnowledgeSourceConfig(
                    id=source_id,
                    name=name_value,
                    kind="datalink",
                    enabled=existing.enabled if existing else True,
                    settings={"mcp_server_id": server_id},
                )
        except (TypeError, ValueError) as error:
            QMessageBox.warning(self, "来源配置无效", str(error))
            return None
        return source

    def _replace_source(self, source: KnowledgeSourceConfig) -> None:
        sources = tuple(
            source if candidate.id == source.id else candidate
            for candidate in self._config.sources
        )
        if not any(candidate.id == source.id for candidate in self._config.sources):
            sources = (*sources, source)
        self._config = WorkspaceKnowledgeConfig(
            enabled=self._enabled.isChecked(),
            sources=sources,
            top_k=self._top_k.value(),
            token_budget=self._budget.value(),
            sync_interval_minutes=self._config.sync_interval_minutes,
        )
        self._save_config()

    def _remove_selected_source(self) -> None:
        item = self._sources.currentItem()
        if item is None:
            return
        source_id = item.data(Qt.ItemDataRole.UserRole)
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
            enabled=self._enabled.isChecked(),
            sources=tuple(
                source for source in self._config.sources if source.id != source_id
            ),
            top_k=self._config.top_k,
            token_budget=self._config.token_budget,
            sync_interval_minutes=self._config.sync_interval_minutes,
        )
        self._save_config()

    def _toggle_selected_source(self) -> None:
        item = self._sources.currentItem()
        if item is None:
            return
        source_id = item.data(Qt.ItemDataRole.UserRole)
        self._config = WorkspaceKnowledgeConfig(
            enabled=self._enabled.isChecked(),
            sources=tuple(
                KnowledgeSourceConfig(
                    id=source.id,
                    name=source.name,
                    kind=source.kind,
                    enabled=not source.enabled if source.id == source_id else source.enabled,
                    settings=source.settings,
                )
                for source in self._config.sources
            ),
            top_k=self._config.top_k,
            token_budget=self._config.token_budget,
            sync_interval_minutes=self._config.sync_interval_minutes,
        )
        self._save_config()

    def _save_config(self) -> None:
        self._config = WorkspaceKnowledgeConfig(
            enabled=self._enabled.isChecked(),
            sources=self._config.sources,
            top_k=self._top_k.value(),
            token_budget=self._budget.value(),
            sync_interval_minutes=self._config.sync_interval_minutes,
        )
        self.save_requested.emit(self._config)

    def _test_selected_source(self) -> None:
        item = self._sources.currentItem()
        if item is not None:
            self.test_source_requested.emit(
                str(item.data(Qt.ItemDataRole.UserRole))
            )

    def _preview_selected_source(self) -> None:
        item = self._sources.currentItem()
        if item is None:
            QMessageBox.information(self, "检索预览", "请先选择一个知识来源。")
            return
        if item.data(Qt.ItemDataRole.UserRole + 1) == "file_kb":
            QMessageBox.information(
                self,
                "检索预览",
                "文件知识库请在“文件知识库”页查看切片和检索预览。",
            )
            return
        query = self._source_query.text().strip()
        if not query:
            QMessageBox.information(self, "检索预览", "请输入检索词。")
            return
        self._source_preview.setPlainText("正在查询只读知识来源…")
        self.preview_source_requested.emit(
            str(item.data(Qt.ItemDataRole.UserRole)),
            query,
        )

    def _preview_file_source(self) -> None:
        source_id = self._file_source.currentData()
        query = self._file_query.text().strip()
        if source_id is None:
            QMessageBox.information(self, "检索预览", "请先创建文件知识库来源。")
            return
        if not query:
            QMessageBox.information(self, "检索预览", "请输入检索词或问题。")
            return
        self._file_preview.setPlainText("正在检索文件切片…")
        self.preview_source_requested.emit(str(source_id), query)

    def _preview_selected_document(self) -> None:
        item = self._documents.currentItem()
        if item is None:
            QMessageBox.information(self, "切片预览", "请先选择一个文件。")
            return
        self._file_preview.setPlainText("正在读取文档切片…")
        self.preview_document_requested.emit(
            str(item.data(Qt.ItemDataRole.UserRole))
        )

    def set_preview(self, data: object) -> None:
        if not isinstance(data, dict):
            return
        kind = data.get("kind")
        if kind == "error":
            message = str(data.get("message", "预览失败。"))
            self._source_preview.setPlainText(message)
            self._file_preview.setPlainText(message)
            self.set_result(message, "error")
            return
        if kind == "document":
            chunks = tuple(data.get("chunks", ()))
            if not chunks:
                self._file_preview.setPlainText("该文档尚无可预览的已索引切片。")
                return
            vector_count = sum(chunk.vector_indexed for chunk in chunks)
            lines = [
                f"切片预览：当前显示前 {len(chunks)} 段"
                + ("；每段均已写入向量索引。" if vector_count == len(chunks)
                   else f"；{vector_count}/{len(chunks)} 段已有向量。")
            ]
            for chunk in chunks:
                location = f" · {chunk.location}" if chunk.location else ""
                vector_label = "向量已索引" if chunk.vector_indexed else "未向量化"
                lines.append(
                    f"\n[切片 {chunk.chunk_index + 1}{location} · {vector_label}]\n"
                    f"{chunk.text}"
                )
            self._file_preview.setPlainText("\n".join(lines))
            return
        if kind != "source":
            return
        result = data.get("result")
        if result is None:
            return
        hits = tuple(getattr(result, "hits", ()))
        errors = tuple(getattr(result, "errors", ()))
        status = getattr(result, "status", "empty")
        if errors:
            rendered = "检索失败：\n" + "\n".join(str(error) for error in errors)
        elif not hits:
            rendered = "没有命中结果。"
        else:
            mode = str(data.get("retrieval_mode", self._retrieval_mode))
            rendered_lines = [
                f"预览结果：{len(hits)} 条 · "
                + ("关键词 + 向量混合检索" if mode == "hybrid_vector"
                   else "关键词检索")
            ]
            for index, hit in enumerate(hits, start=1):
                citation = hit.citation
                location = f" · {citation.location}" if citation.location else ""
                metadata = hit.metadata or {}
                similarity = metadata.get("vector_similarity")
                score_text = (
                    f" · 向量相似度 {float(similarity):.3f}"
                    if isinstance(similarity, (int, float))
                    else ""
                )
                rendered_lines.append(
                    f"\n[{index}] {citation.title}{location}{score_text}\n{hit.text}"
                )
            rendered = "\n".join(rendered_lines)
        source_id = str(data.get("source_id", ""))
        source = next(
            (item for item in self._config.sources if item.id == source_id),
            None,
        )
        target = (
            self._file_preview
            if source is not None and source.kind == "file_kb"
            else self._source_preview
        )
        target.setPlainText(rendered)
        if status == "failed":
            self.set_result("知识来源预览失败。", "error")

    def _upload_file(self) -> None:
        source_id = self._file_source.currentData()
        if source_id is None:
            QMessageBox.information(
                self, "上传文件", "请先创建文件知识库来源。"
            )
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择知识文件",
            "",
            "支持的文件 (*.txt *.csv *.xlsx *.parquet *.pdf)",
        )
        if path:
            self.upload_requested.emit(
                str(source_id),
                path,
            )

    def _delete_selected_document(self) -> None:
        item = self._documents.currentItem()
        if item is not None:
            self.delete_document_requested.emit(
                str(item.data(Qt.ItemDataRole.UserRole))
            )

    def _update_actions(self, *_args: object) -> None:
        source = self._sources.currentItem()
        self._remove_source.setEnabled(source is not None)
        self._edit_source.setEnabled(source is not None)
        self._toggle_source.setEnabled(source is not None)
        self._test_source.setEnabled(source is not None)
        source_kind = source.data(Qt.ItemDataRole.UserRole + 1) if source else None
        self._preview_source.setEnabled(
            source is not None and source_kind != "file_kb"
        )
        self._upload.setEnabled(self._file_source.currentData() is not None)
        self._preview_file.setEnabled(self._file_source.currentData() is not None)
        self._preview_document.setEnabled(self._documents.currentItem() is not None)
        self._delete_document.setEnabled(self._documents.currentItem() is not None)


__all__ = ["KnowledgePage"]
