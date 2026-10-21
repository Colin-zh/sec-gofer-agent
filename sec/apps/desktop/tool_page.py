"""Resource previews and controls backed by the desktop runtime."""

from dataclasses import dataclass, field
import json
from typing import Literal

from PySide6.QtCore import QPointF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen, QPolygonF, QResizeEvent
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QHeaderView, QHBoxLayout, QLabel, QLineEdit,
    QListView, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton,
    QSplitter, QStyle, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

ToolKind = Literal["agent", "prompt", "tool", "skill", "extension", "mcp"]
TOOL_CATEGORIES: tuple[tuple[ToolKind, str], ...] = (
    ("agent", "智能体"), ("prompt", "提示词库"), ("tool", "工具"),
    ("skill", "技能"), ("mcp", "MCP"), ("extension", "插件"),
)

_CATEGORY_COPY = {
    "agent": (
        "选择当前 Agent；运行期间的切换会排队，并在下一次 Trace 生效。",
        "智能体说明", "当前选择", "尚无 Agent。请检查工作区智能体配置后重新加载。",
    ),
    "prompt": (
        "浏览可复用提示词；启用后可通过 /prompt:名称 显式调用，不会自动加入对话。",
        "模板内容", "调用方式", "暂无提示词。添加工作区提示词后重新加载。",
    ),
    "tool": (
        "内置工具固定可用、不可停用；自定义工具来自扩展与 MCP，通过启停其来源来增减。",
        "工具定义", "来源与权限", "暂无可用工具。启用插件或 MCP 服务后重新加载。",
    ),
    "skill": (
        "技能目录自动提供给当前 Agent，匹配的 required 技能会在模型请求前加载，其余按需使用。",
        "技能指引", "使用方式", "暂无技能。添加工作区技能目录后重新加载。",
    ),
    "mcp": (
        "MCP 服务状态与启用配置由 Sec Client 管理；启用的工具仍须逐项审批。",
        "服务状态", "连接与启用", "暂无已发现的 MCP 服务。请配置服务后重新加载。",
    ),
    "extension": (
        "管理已安装的可信插件；worker 支持工具热更新，进程内模式支持完整扩展贡献。",
        "安装信息", "执行与信任", "暂无已安装插件。请在当前 Python 环境安装插件后重新加载。",
    ),
}

_FIELD_LABELS = {
    "id": "标识 · id",
    "name": "名称 · name",
    "description": "描述 · description",
    "instructions": "系统指令 · instructions",
    "when_to_use": "适用场景 · when_to_use",
    "schema_version": "格式版本 · schema_version",
    "digest": "内容摘要 · digest",
    "path": "配置文件 · path",
    "capabilities": "能力授权 · capabilities",
    "tools": "工具 · tools",
    "skills": "技能 · skills",
    "mcp_servers": "MCP 服务 · mcp_servers",
    "extensions": "插件 · extensions",
    "limits": "执行限制 · limits",
    "max_model_calls": "模型调用上限 · max_model_calls",
    "max_tool_calls": "工具调用上限 · max_tool_calls",
    "delegation": "委派配置 · delegation",
    "allowed_agents": "可委派智能体 · allowed_agents",
    "max_depth": "委派深度 · max_depth",
    "fanout": "并发分支上限 · fanout",
    "budget_slice": "委派预算 · budget_slice",
    "input_schema": "输入参数 · input_schema",
    "output_schema": "输出结构 · output_schema",
    "risk_level": "风险等级 · risk_level",
    "retry_safe": "可安全重试 · retry_safe",
    "safe_parallel": "可安全并行 · safe_parallel",
    "source": "来源 · source",
    "metadata": "元数据 · metadata",
    "content": "正文 · content",
    "status": "运行状态 · status",
    "config": "配置 · config",
}


@dataclass(frozen=True)
class ToolEntry:
    kind: ToolKind
    name: str
    description: str
    content: str
    enabled: bool
    execution_mode: Literal["in_process", "worker"] = "in_process"
    builtin: bool = False
    origin_kind: str | None = None
    origin_name: str | None = None
    details: dict[str, object] = field(default_factory=dict)
    editable_content: str | None = None
    edit_revision: str | None = None


@dataclass(frozen=True)
class ToolInventory:
    entries: tuple[ToolEntry, ...] = ()
    permission_mode: str = "normal"
    busy: bool = False


class PermissionModeComboBox(QComboBox):
    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#68707c" if self.isEnabled() else "#a5abb4"), 1.5))
        center = QPointF(self.width() - 16, self.height() / 2)
        painter.drawPolyline(QPolygonF([
            center + QPointF(-4, -2), center + QPointF(0, 2), center + QPointF(4, -2),
        ]))


class ToolPage(QWidget):
    back_requested = Signal()
    activation_requested = Signal(str, str, bool)
    agent_requested = Signal(str)
    reload_requested = Signal()
    permission_requested = Signal(str)
    command_requested = Signal(str)
    save_requested = Signal(str, str, str, str)

    def __init__(self) -> None:
        super().__init__()
        self._inventory = ToolInventory()
        self._kind: ToolKind = "prompt"
        self._pending = False
        self._ready = False
        self._updating = False
        self._drafts: dict[tuple[str, str], tuple[str, str]] = {}
        self._editing_entry: ToolEntry | None = None
        self.setObjectName("capabilityPage")
        self.setStyleSheet(
            "QWidget#capabilityPage { background: #f7f8fa; color: #202124; }"
            "QLabel { color: #202124; background: transparent; }"
            "QLabel#sessionTitle { color: #222831; font-size: 14px; font-weight: 600; }"
            "QLabel#subtle { color: #8a9099; font-size: 11px; }"
            "QPushButton { background: transparent; border: 0; border-radius: 8px;"
            "color: #3b424d; padding: 8px 10px; }"
            "QPushButton:hover, QPushButton:focus { background: #e6e9ed; }"
            "QPushButton:disabled { color: #9299a3; }"
            "QPushButton#primary { background: #252b35; color: white; font-weight: 600;"
            "border: 1px solid #252b35; padding: 9px 16px; }"
            "QPushButton#primary:hover { background: #3a4350; border-color: #3a4350; }"
            "QPushButton#primary:disabled { background: #e6e9ed; color: #9299a3;"
            "border-color: #e1e4e8; }"
            "QCheckBox { color: #68707c; spacing: 6px; }"
            "QListWidget { background: white; border: 1px solid #e1e4e8;"
            "border-radius: 10px; padding: 6px; outline: 0; }"
            "QListWidget::item { padding: 10px 8px; border-radius: 6px; color: #202124; }"
            "QListWidget::item:hover { background: #f0f2f5; }"
            "QListWidget::item:selected { background: #dfe7f2; color: #202124; }"
            "QPlainTextEdit { background: white; color: #202124; border: 1px solid #e1e4e8;"
            "border-radius: 10px; padding: 12px; selection-background-color: #dfe7f2;"
            "selection-color: #202124; }"
            "QPlainTextEdit:focus, QLineEdit:focus { border-color: #a8b8cf; }"
            "QComboBox { padding: 7px 32px 7px 12px; background: white; color: #202124;"
            "border: 1px solid #dfe3ea; border-radius: 8px; font-size: 12px;"
            "min-height: 18px; combobox-popup: 0; }"
            "QComboBox:hover { background: #f0f2f5; border-color: #cbd2dc; }"
            "QComboBox:focus, QComboBox:on { border-color: #a8b8cf; background: #edf2fa; }"
            "QComboBox:disabled { background: #f0f2f5; color: #9299a3; border-color: #e1e4e8; }"
            "QComboBox::drop-down { border: 0; width: 28px; background: transparent; }"
            "QComboBox::down-arrow { image: none; }"
            "QLineEdit { background: white; color: #202124; padding: 9px 12px;"
            "border: 1px solid #dfe3ea; border-radius: 8px; }"
            "QLabel#resourceName { color: #222831; font-size: 14px; font-weight: 600; }"
            "QLabel#resourceStatus { color: #3b424d; background: #edf2fa;"
            "padding: 5px 9px; border-radius: 6px; }"
            "QTabWidget::pane { border: 0; background: transparent; }"
            "QTabBar::tab { padding: 8px 12px; margin-right: 4px; color: #68707c;"
            "background: transparent; border: 0; border-radius: 8px; }"
            "QTabBar::tab:hover { background: #e6e9ed; }"
            "QTabBar::tab:selected { color: #202124; background: #dfe7f2; }"
            "QSplitter::handle { background: #e1e4e8; width: 1px; height: 1px; }"
            "QTreeWidget { background: white; color: #202124; border: 1px solid #e1e4e8;"
            "border-radius: 10px; padding: 6px; }"
            "QTreeWidget::item { padding: 6px 4px; }"
            "QTreeWidget::item:selected { background: #dfe7f2; color: #202124; }"
            "QHeaderView::section { background: #f0f2f5; color: #68707c;"
            "padding: 8px; border: 0; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        heading = QHBoxLayout()
        back = QPushButton("返回对话")
        back.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowBack))
        back.clicked.connect(self.back_requested)
        self._title = QLabel()
        self._title.setObjectName("sessionTitle")
        heading.addWidget(self._title)
        heading.addStretch()
        heading.addWidget(back)
        self._summary = QLabel()
        self._summary.setObjectName("subtle")
        self._reload = QPushButton("重新加载")
        self._reload.setToolTip("重新发现工作区资源、Agent 与 MCP 服务；运行中的 Trace 保持原能力快照")
        self._reload.clicked.connect(self.reload_requested)
        heading.addWidget(self._reload)
        layout.addLayout(heading)
        layout.addWidget(self._summary)
        self._explanation = QLabel()
        self._explanation.setWordWrap(True)
        layout.addWidget(self._explanation)
        self._search = QLineEdit()
        self._search.setClearButtonEnabled(True)
        self._search.setAccessibleName("搜索当前能力资源")
        self._search.textChanged.connect(self._filter)
        layout.addWidget(self._search)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        self._splitter = splitter
        self._list = QListWidget()
        self._list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self._list.setMinimumWidth(160)
        self._list.setMaximumWidth(300)
        self._list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._list.currentItemChanged.connect(self._select)
        splitter.addWidget(self._list)
        detail = QWidget()
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(12, 0, 0, 0)
        detail_layout.setSpacing(10)
        detail_heading = QHBoxLayout()
        self._name = QLabel()
        self._name.setObjectName("resourceName")
        self._name.setTextFormat(Qt.TextFormat.PlainText)
        self._name.setWordWrap(True)
        detail_heading.addWidget(self._name, 1)
        self._state = QLabel()
        self._state.setObjectName("resourceStatus")
        detail_heading.addWidget(self._state)
        detail_layout.addLayout(detail_heading)
        self._description = QLabel()
        self._description.setTextFormat(Qt.TextFormat.PlainText)
        self._description.setWordWrap(True)
        detail_layout.addWidget(self._description)
        self._enabled = QCheckBox("启用此资源")
        self._enabled.clicked.connect(self._toggle)
        detail_layout.addWidget(self._enabled)
        self._execution_mode = QComboBox()
        self._execution_mode.setAccessibleName("插件执行方式")
        self._execution_mode.addItem("独立 worker · 支持工具代码热更新", "worker")
        self._execution_mode.addItem("进程内 · 支持完整扩展贡献", "in_process")
        self._execution_mode.currentIndexChanged.connect(self._update_controls)
        detail_layout.addWidget(self._execution_mode)
        self._tabs = QTabWidget()
        self._preview = QPlainTextEdit()
        self._preview.setReadOnly(True)
        self._preview.setPlaceholderText("选择左侧资源查看内容")
        self._tabs.addTab(self._preview, "内容")
        self._guidance = QPlainTextEdit()
        self._guidance.setReadOnly(True)
        self._tabs.addTab(self._guidance, "配置说明")
        self._fields = QTreeWidget()
        self._fields.setHeaderLabels(["配置字段", "实际值"])
        self._fields.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self._fields.header().setStretchLastSection(True)
        self._fields.setAccessibleName("资源完整配置字段")
        self._fields.setWordWrap(True)
        self._fields.setTextElideMode(Qt.TextElideMode.ElideNone)
        self._tabs.insertTab(0, self._fields, "完整配置")
        editor_pane = QWidget()
        editor_layout = QVBoxLayout(editor_pane)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        self._edit_hint = QLabel()
        self._edit_hint.setWordWrap(True)
        self._edit_hint.setTextFormat(Qt.TextFormat.PlainText)
        editor_layout.addWidget(self._edit_hint)
        self._editor = QPlainTextEdit()
        self._editor.setAccessibleName("资源配置源文件")
        self._editor.textChanged.connect(self._draft_changed)
        editor_layout.addWidget(self._editor, 1)
        edit_actions = QHBoxLayout()
        self._save = QPushButton("校验并保存")
        self._save.setObjectName("primary")
        self._save.clicked.connect(self._save_config)
        self._revert = QPushButton("放弃修改")
        self._revert.clicked.connect(self._revert_config)
        edit_actions.addWidget(self._save)
        edit_actions.addWidget(self._revert)
        edit_actions.addStretch()
        editor_layout.addLayout(edit_actions)
        self._tabs.addTab(editor_pane, "编辑配置")
        detail_layout.addWidget(self._tabs, 1)
        detail_actions = QHBoxLayout()
        self._insert = QPushButton("填入输入框")
        self._insert.setToolTip("仅填入命令，不立即执行；现有草稿会保留")
        self._insert.clicked.connect(self._insert_command)
        detail_actions.addWidget(self._insert)
        self._copy = QPushButton("复制内容")
        self._copy.clicked.connect(self._copy_content)
        detail_actions.addWidget(self._copy)
        detail_actions.addStretch()
        detail_layout.addLayout(detail_actions)
        splitter.addWidget(detail)
        splitter.setStretchFactor(1, 1)
        layout.addWidget(splitter, 1)
        self._permissions = QWidget()
        permissions = QHBoxLayout(self._permissions)
        permissions.setContentsMargins(0, 0, 0, 0)
        permissions.addWidget(QLabel("工具执行权限（全局）"))
        self._mode = PermissionModeComboBox()
        self._mode.setAccessibleName("工具执行权限")
        self._mode.setView(QListView(self._mode))
        self._mode.view().setSpacing(2)
        self._mode.view().setStyleSheet(
            "QListView { background: white; color: #202124; border: 1px solid #dfe3ea;"
            "border-radius: 8px; padding: 6px; outline: 0; font-size: 12px; }"
            "QListView::item { padding: 9px 12px; border-radius: 6px; }"
            "QListView::item:hover, QListView::item:selected { background: #edf2fa; color: #202124; }"
        )
        for label, mode in (
            ("普通 · 按策略审批", "normal"),
            ("规划 · 只读", "plan"),
            ("自动 · 减少审批", "auto"),
        ):
            self._mode.addItem(label, mode)
            self._mode.setItemData(
                self._mode.count() - 1, QSize(220, 36), Qt.ItemDataRole.SizeHintRole,
            )
        self._mode.setMaxVisibleItems(self._mode.count())
        self._mode.activated.connect(self._change_mode)
        permissions.addWidget(self._mode)
        permissions.addStretch()
        layout.addWidget(self._permissions)
        self._warning = QLabel(
            "启用不等于免审批。插件可执行本机代码，仅启用可信来源。"
            "进程内扩展和全局权限只能在空闲时修改；worker 工具与资源可在安全边界刷新。"
        )
        self._warning.setWordWrap(True)
        self._warning.setObjectName("subtle")
        layout.addWidget(self._warning)
        self._feedback = QLabel()
        self._feedback.setWordWrap(True)
        self._feedback.setTextFormat(Qt.TextFormat.PlainText)
        self._feedback.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._feedback)
        self.show_category("prompt")

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._splitter.setOrientation(
            Qt.Orientation.Vertical if self.width() < 720
            else Qt.Orientation.Horizontal
        )

    def show_category(self, kind: ToolKind) -> None:
        changed = self._kind != kind
        self._kind = kind
        self._title.setText(dict(TOOL_CATEGORIES)[kind])
        self._feedback.clear()
        explanation, content_title, settings_title, _empty = _CATEGORY_COPY[kind]
        self._explanation.setText(explanation)
        self._tabs.setTabText(1, content_title)
        self._tabs.setTabText(2, settings_title)
        self._search.setPlaceholderText(f"搜索{dict(TOOL_CATEGORIES)[kind]}名称或描述")
        if changed:
            self._search.clear()
            self._tabs.setCurrentIndex(0)
        self._permissions.setVisible(kind in {"tool", "mcp", "extension"})
        self._warning.setVisible(kind in {"tool", "mcp", "extension"})
        self._insert.setVisible(kind in {"prompt", "skill"})
        self.set_inventory(self._inventory)

    def set_inventory(self, inventory: ToolInventory) -> None:
        current = self._list.currentItem()
        selected = current.data(Qt.ItemDataRole.UserRole).name if current else None
        self._inventory = inventory
        self._pending = False
        self._updating = True
        self._list.clear()
        for entry in inventory.entries:
            if entry.kind != self._kind:
                continue
            item = QListWidgetItem(
                f"{entry.name}  {self._entry_state(entry)}\n"
                f"{' '.join(entry.description.split()) or '暂无描述'}"
            )
            item.setData(Qt.ItemDataRole.UserRole, entry)
            item.setToolTip(entry.description)
            self._list.addItem(item)
            if entry.name == selected:
                self._list.setCurrentItem(item)
        if self._list.currentItem() is None and self._list.count():
            self._list.setCurrentRow(0)
        if not self._list.count():
            self._name.setText("暂无资源")
            self._description.setText(_CATEGORY_COPY[self._kind][3])
            self._state.clear()
            self._preview.setPlainText(_CATEGORY_COPY[self._kind][3])
            self._guidance.clear()
            self._fields.clear()
            self._editing_entry = None
            self._editor.clear()
            self._edit_hint.setText("没有选中的资源。")
            self._enabled.setChecked(False)
        self._mode.setCurrentIndex(self._mode.findData(inventory.permission_mode))
        self._updating = False
        self._filter()
        self._update_controls()

    @staticmethod
    def _entry_state(entry: ToolEntry) -> str:
        if entry.kind == "agent":
            return (
                "下一轮生效" if "下一次 Trace" in entry.description
                else "当前" if entry.enabled else "可选"
            )
        if entry.kind == "tool" and entry.builtin:
            return "内置"
        return "已启用" if entry.enabled else "已停用"

    def _filter(self, _text: str = "") -> None:
        query = self._search.text().strip().casefold()
        visible = 0
        for index in range(self._list.count()):
            item = self._list.item(index)
            entry: ToolEntry = item.data(Qt.ItemDataRole.UserRole)
            matches = query in f"{entry.name} {entry.description}".casefold()
            item.setHidden(not matches)
            visible += int(matches)
        total = self._list.count()
        enabled = sum(
            self._list.item(index).data(Qt.ItemDataRole.UserRole).enabled
            for index in range(total)
        )
        self._summary.setText(
            f"{visible} / {total} 项 · 已启用 {enabled}" if not query or visible
            else f"没有匹配的资源 · 共 {total} 项"
        )

    def _insert_command(self) -> None:
        selected = self._list.currentItem()
        if selected is not None:
            entry: ToolEntry = selected.data(Qt.ItemDataRole.UserRole)
            if entry.kind in {"prompt", "skill"} and entry.enabled:
                self.command_requested.emit(f"/{entry.kind}:{entry.name}")

    def _copy_content(self) -> None:
        current = self._tabs.currentWidget()
        if current is self._fields and self._editing_entry is not None:
            content = json.dumps(self._editing_entry.details, ensure_ascii=False, indent=2)
        elif current is self._guidance:
            content = self._guidance.toPlainText()
        elif self._tabs.currentIndex() == 3:
            content = self._editor.toPlainText()
        else:
            content = self._preview.toPlainText()
        QApplication.clipboard().setText(content)

    def set_ready(self) -> None:
        self._ready = True
        self._update_controls()

    def set_busy(self, busy: bool) -> None:
        self._inventory = ToolInventory(
            self._inventory.entries, self._inventory.permission_mode, busy,
        )
        self._update_controls()

    def show_result(self, message: str, kind: str) -> None:
        self._feedback.setStyleSheet("color: #b42318;" if kind == "error" else "color: #25734c;")
        self._feedback.setText(message)

    def mark_saved(self, kind: str, name: str) -> None:
        self._drafts.pop((kind, name), None)

    def _select(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if current is not None:
            entry: ToolEntry = current.data(Qt.ItemDataRole.UserRole)
            self._render_configuration(entry)
            self._name.setText(entry.name)
            self._description.setText(entry.description or "暂无描述")
            self._state.setText(self._entry_state(entry))
            self._preview.setPlainText(f"{entry.name}\n{entry.description}\n\n{entry.content}")
            guidance = {
                "agent": "选择列表中的智能体即提交切换，不创建新 Session。运行中排队到下一次 Trace 生效。",
                "prompt": f"调用命令：/prompt:{entry.name}\n\n启用后可填入输入框，再补充参数并发送。模板仅显式调用时展开；可在编辑配置中修改已发现的源文件。",
                "skill": f"显式调用：/skill:{entry.name}\n\n启用后技能目录可供 Agent 发现；匹配的 required 技能会提前加载。可在编辑配置中修改元数据与技能正文。",
                "tool": (
                    "内置工具固定可用，不支持单独停用。"
                    if entry.builtin else
                    f"来源：{entry.origin_kind or '未知'} / {entry.origin_name or '未知'}\n\n"
                    "开关控制整个来源，不是单个工具；同源工具会一起受影响。"
                ) + "\n\n启用不代表免审批；下方权限设置影响所有工具。",
                "mcp": "开关控制此服务的启用状态，不代表连接一定成功；实际连接结果请查看服务状态。\n\n可编辑 enabled 和 timeout；命令、参数、URL、环境变量和请求头受保护，不显示、不覆盖。即使服务已停用，保存校验也需要环境变量引用可解析。服务提供的工具仍受全局权限策略控制。",
                "extension": "worker：仅支持工具贡献，可热更新工具代码。\n进程内：支持工具、命令等完整贡献，代码更新需要重启宿主。\n\n切换执行方式前须先停用插件；仅启用可信来源，此页不会导入未启用插件。",
            }
            self._guidance.setPlainText(guidance[entry.kind])
            self._enabled.setChecked(entry.enabled)
            self._execution_mode.setCurrentIndex(
                self._execution_mode.findData(entry.execution_mode),
            )
            if entry.kind == "agent":
                self._enabled.setChecked(False)
                if not self._updating and self._ready:
                    self._pending = True
                    self.agent_requested.emit(entry.name)
        self._update_controls()

    def _render_configuration(self, entry: ToolEntry) -> None:
        self._fields.clear()
        for key, value in entry.details.items():
            self._add_field(None, key, value)
        if not entry.details:
            self._add_field(None, "配置数据", "运行时未提供结构化字段")
        self._fields.expandToDepth(1)
        self._fields.setToolTip(
            "AgentCard 的空能力列表表示未授权；未设置的可选限制与 0 不等价。"
            if entry.kind == "agent" else
            "展示资源加载器提供的真实字段；运行状态与安装元数据不作为可写配置。"
        )
        self._editing_entry = entry
        key = (entry.kind, entry.name)
        draft = self._drafts.get(key)
        if draft is not None and draft[0] == entry.editable_content:
            del self._drafts[key]
            draft = None
        self._editor.blockSignals(True)
        self._editor.setPlainText(
            draft[0] if draft else entry.editable_content or ""
        )
        self._editor.blockSignals(False)
        if entry.editable_content is None:
            self._edit_hint.setText(
                "此资源没有可编辑的配置源。内置定义、工具 Schema、安装元数据和运行状态只读；"
                "插件启停与执行方式通过上方控件配置。"
            )
        elif draft and draft[1] != entry.edit_revision:
            self._edit_hint.setText(
                "源文件已更新，草稿已保留。保存会拒绝覆盖外部修改；请复制草稿后放弃修改并重新编辑。"
            )
        else:
            source_format = entry.details.get("format", "配置源")
            self._edit_hint.setText(
                f"编辑格式：{source_format}。保存前由对应资源加载器校验；"
                "空闲时保存并重新加载。未保存草稿在切换资源时保留。"
            )

    def _add_field(
        self, parent: QTreeWidgetItem | None, key: str, value: object,
    ) -> None:
        structured = isinstance(value, (dict, list, tuple))
        display = (
            f"{len(value)} 项" if structured
            else "未设置" if value is None
            else json.dumps(value, ensure_ascii=False) if isinstance(value, bool)
            else str(value)
        )
        item = QTreeWidgetItem([_FIELD_LABELS.get(key, key), display])
        item.setToolTip(1, display)
        if parent is None:
            self._fields.addTopLevelItem(item)
        else:
            parent.addChild(item)
        if isinstance(value, dict):
            for child_key, child in value.items():
                self._add_field(item, str(child_key), child)
        elif isinstance(value, (list, tuple)):
            for index, child in enumerate(value):
                self._add_field(item, str(index + 1), child)

    def _draft_changed(self) -> None:
        entry = self._editing_entry
        if entry is not None and entry.editable_content is not None:
            key = (entry.kind, entry.name)
            revision = self._drafts.get(key, ("", entry.edit_revision or ""))[1]
            if self._editor.toPlainText() == entry.editable_content:
                self._drafts.pop(key, None)
            else:
                self._drafts[key] = (self._editor.toPlainText(), revision)
        self._update_controls()

    def _save_config(self) -> None:
        entry = self._editing_entry
        if entry is None or not self._save.isEnabled():
            return
        content, revision = self._drafts[(entry.kind, entry.name)]
        self._pending = True
        self._update_controls()
        self.save_requested.emit(entry.kind, entry.name, content, revision)

    def _revert_config(self) -> None:
        entry = self._editing_entry
        if entry is not None:
            self._drafts.pop((entry.kind, entry.name), None)
            self._render_configuration(entry)
            self._update_controls()

    def _update_controls(self) -> None:
        editable = self._ready and not self._pending
        selected = self._list.currentItem()
        entry = None if selected is None else selected.data(Qt.ItemDataRole.UserRole)
        is_builtin_tool = self._kind == "tool" and entry is not None and entry.builtin
        origin_kind = entry.origin_kind if self._kind == "tool" and entry is not None else None
        resource_editable = (
            editable
            and selected is not None
            and entry.kind != "agent"
            and not is_builtin_tool
            and (
                not self._inventory.busy
                or entry.kind in {"skill", "prompt", "mcp"}
                or origin_kind in {"mcp", "worker"}
                or entry.kind == "extension" and self._execution_mode.currentData() == "worker"
            )
        )
        self._enabled.setVisible(self._kind != "agent" and not is_builtin_tool)
        self._enabled.setEnabled(resource_editable)
        self._execution_mode.setVisible(self._kind == "extension")
        self._execution_mode.setEnabled(editable and entry is not None and not entry.enabled)
        self._enabled.setText({
            "prompt": "启用此提示词",
            "skill": "启用此技能",
            "mcp": "启用此 MCP 服务",
            "extension": "启用此插件",
            "tool": "启用工具来源（影响同源工具）",
        }.get(self._kind, "启用此资源"))
        self._insert.setEnabled(
            editable and entry is not None and entry.enabled
            and self._kind in {"prompt", "skill"}
        )
        self._copy.setEnabled(entry is not None)
        self._reload.setEnabled(self._ready and not self._pending)
        self._mode.setEnabled(editable and not self._inventory.busy)
        config_editable = (
            editable and not self._inventory.busy and entry is not None
            and entry.editable_content is not None and entry.edit_revision is not None
        )
        self._editor.setReadOnly(not config_editable)
        dirty = entry is not None and (entry.kind, entry.name) in self._drafts
        self._save.setEnabled(config_editable and dirty)
        self._revert.setEnabled(editable and dirty)

    def _toggle(self, checked: bool) -> None:
        item = self._list.currentItem()
        if item is None:
            return
        entry: ToolEntry = item.data(Qt.ItemDataRole.UserRole)
        if entry.kind == "agent" or (entry.kind == "tool" and entry.builtin):
            self._enabled.setChecked(False)
            return
        self._enabled.setChecked(entry.enabled)
        self._pending = True
        self._update_controls()
        if entry.kind == "tool":
            self.activation_requested.emit(entry.origin_kind, entry.origin_name, checked)
            return
        kind = (
            "worker" if entry.kind == "extension"
            and self._execution_mode.currentData() == "worker" else entry.kind
        )
        self.activation_requested.emit(kind, entry.name, checked)

    def _change_mode(self, index: int) -> None:
        mode = self._mode.itemData(index)
        self._mode.setCurrentIndex(self._mode.findData(self._inventory.permission_mode))
        self._pending = True
        self._update_controls()
        self.permission_requested.emit(mode)
