"""Main PyQt6 window for the local file searcher.

The interface is intentionally compact: a slim header, four tabs and a status
line.  Long pages scroll vertically, result/history/favorite lists support
kinetic finger scrolling, and behaviour switches live in the Help dialog so the
search page stays focused on searching.

The public attributes used by the test-suite (``root_edit``, ``query_edit``,
``results_model``, ``history_list`` ...) are kept stable.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from PyQt6.QtCore import QPoint, QSettings, QSize, Qt, QTimer, QUrl
from PyQt6.QtGui import (
    QAction,
    QColor,
    QDesktopServices,
    QIcon,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QScroller,
    QScrollerProperties,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QSystemTrayIcon,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from . import autostart
from .core import (
    MATCH_MODES,
    QueryMatcher,
    SearchError,
    SearchOptions,
    display_datetime,
    format_duration,
    format_size,
    normalize_root_path,
    now_iso,
    path_key,
)
from .database import (
    FavoriteFileRecord,
    FavoriteFolderRecord,
    HistoryDatabase,
    ScheduledTaskRecord,
    ScheduledTaskRunRecord,
    SearchRecordSummary,
    default_database_path,
    default_favorites_directory,
    is_writable_directory,
)
from .favorites import (
    FavoritesError,
    FavoritesManager,
    sanitize_folder_name,
)
from .results_model import ResultsTable, ResultsTableModel
from .worker import SearchSummary, SearchWorker

MODE_ITEMS = (
    ("contains", "包含"),
    ("wildcard", "通配符 (* ?)"),
    ("regex", "正则表达式"),
)

TARGET_ITEMS = (
    ("files", "文件"),
    ("folders", "文件夹"),
    ("all", "文件和文件夹"),
)

STATUS_FILTER_ITEMS = (
    ("all", "全部状态"),
    ("changed", "仅显示变更"),
    ("new", "仅新增"),
    ("deleted", "仅已删除"),
    ("modified", "仅已修改"),
    ("first", "仅首次记录"),
    ("unchanged", "仅未变化"),
)

STAT_CARDS = (
    ("total", "总数", "#0F172A", "#F1F5F9", "#E2E8F0"),
    ("new", "新增", "#15803D", "#F0FDF4", "#DCFCE7"),
    ("deleted", "删除", "#B91C1C", "#FEF2F2", "#FEE2E2"),
    ("modified", "修改", "#B45309", "#FFFBEB", "#FDE68A"),
    ("unchanged", "未变", "#475569", "#F8FAFC", "#E2E8F0"),
    ("first", "首次", "#1D4ED8", "#EFF6FF", "#DBEAFE"),
)

AUTHOR_NAME = "魔术师"
GITHUB_URL = "https://github.com/moshushiwwq"
GITHUB_DISPLAY = "www.GitHub.com/moshushiwwq"


def build_app_icon() -> QIcon:
    """Draw a simple magnifier icon; no emoji font is involved."""

    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#2563EB"))
    painter.drawRoundedRect(2, 2, 60, 60, 14, 14)

    pen = QPen(QColor("#FFFFFF"), 5)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(15, 13, 28, 28)
    painter.drawLine(QPoint(40, 38), QPoint(50, 49))
    painter.end()
    return QIcon(pixmap)


def _shorten(text: str, max_chars: int) -> str:
    clean = " ".join(str(text).split())
    if len(clean) <= max_chars:
        return clean
    return clean[: max(1, max_chars - 3)] + "..."


def _shorten_middle(text: str, max_chars: int) -> str:
    clean = str(text)
    if len(clean) <= max_chars:
        return clean
    keep = max(4, max_chars - 3)
    left = (keep + 1) // 2
    right = keep - left
    return clean[:left] + "..." + clean[-right:]


def enable_kinetic_scrolling(view: QAbstractItemView | QScrollArea) -> None:
    """Enable finger/touch dragging without breaking ordinary mouse use."""

    # The offscreen/minimal Qt plugins do not implement real touch input and
    # QScroller there adds a noticeable delay to every event-loop turn, which
    # makes the headless test-suite an order of magnitude slower.
    if QApplication.platformName().lower() in {"offscreen", "minimal"}:
        return
    target = view.viewport() if hasattr(view, "viewport") else view
    if target is None:
        return
    try:
        QScroller.grabGesture(target, QScroller.ScrollerGestureType.TouchGesture)
        scroller = QScroller.scroller(target)
        properties = scroller.scrollerProperties()
        properties.setScrollMetric(
            QScrollerProperties.ScrollMetric.VerticalOvershootPolicy,
            QScrollerProperties.OvershootPolicy.OvershootAlwaysOff,
        )
        properties.setScrollMetric(
            QScrollerProperties.ScrollMetric.HorizontalOvershootPolicy,
            QScrollerProperties.OvershootPolicy.OvershootAlwaysOff,
        )
        properties.setScrollMetric(
            QScrollerProperties.ScrollMetric.DragVelocitySmoothingFactor, 0.4
        )
        scroller.setScrollerProperties(properties)
    except (AttributeError, RuntimeError):
        # Touch scrolling is a progressive enhancement; a platform plugin may
        # not expose QScroller at all.
        pass


class ScrollPage(QScrollArea):
    """A tab page whose content scrolls vertically when the window is small."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ScrollPage")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setSizeAdjustPolicy(
            QScrollArea.SizeAdjustPolicy.AdjustIgnored
        )
        self.viewport().setAutoFillBackground(False)

        self.content = QWidget()
        self.content.setObjectName("TabPage")
        self.content.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.MinimumExpanding
        )
        self.layout = QVBoxLayout(self.content)
        self.layout.setContentsMargins(2, 10, 2, 4)
        self.layout.setSpacing(10)
        self.setWidget(self.content)
        enable_kinetic_scrolling(self)


class PlainPage(QWidget):
    """A tab page that lets its inner list/table do the scrolling."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TabPage")
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(2, 10, 2, 2)
        self.layout.setSpacing(8)


@dataclass(slots=True)
class HistoryGroup:
    """All runs of the same folder + keyword, newest first."""

    key: str
    root: str
    query: str
    match_mode: str
    case_sensitive: bool
    include_hidden: bool
    include_folders: bool
    folders_only: bool
    records: list[SearchRecordSummary] = field(default_factory=list)

    @property
    def latest(self) -> SearchRecordSummary:
        return self.records[0]

    @property
    def count(self) -> int:
        return len(self.records)

    @property
    def total_runs(self) -> int:
        return sum(max(1, record.run_count) for record in self.records)

    @property
    def latest_id(self) -> int:
        return self.records[0].id


class FavoriteFolderDialog(QDialog):
    """Choose an existing favorite folder or type a new one."""

    def __init__(
        self,
        parent: QWidget,
        folder_names: list[str],
        suggested: str = "",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("收藏到")
        self.setModal(True)
        self.setMinimumWidth(380)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        title = QLabel("选择一个收藏夹，或直接输入新的名称")
        title.setObjectName("DialogTitle")
        layout.addWidget(title)

        self.combo = QComboBox()
        self.combo.setEditable(True)
        self.combo.addItems(folder_names)
        self.combo.setCurrentIndex(-1)
        if suggested:
            self.combo.setCurrentText(suggested)
        layout.addWidget(self.combo)

        hint = QLabel(
            "收藏会把文件复制到收藏夹根目录下的对应文件夹，原文件不会被移动。"
        )
        hint.setObjectName("HintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("收藏")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _accept_if_valid(self) -> None:
        if not self.combo.currentText().strip():
            QMessageBox.warning(self, "收藏夹名称", "请输入或选择一个收藏夹名称。")
            return
        self.accept()

    def chosen_name(self) -> str:
        return self.combo.currentText().strip()


class HelpDialog(QDialog):
    """Help, behaviour switches and tips, kept out of the search page."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self.window_ref = window
        self.setWindowTitle("帮助 · 文件搜索")
        self.setModal(False)
        self.resize(760, 520)
        self.setMinimumSize(620, 420)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.nav = QListWidget()
        self.nav.setObjectName("HelpNav")
        self.nav.setFixedWidth(156)
        self.nav.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.nav.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for title in ("使用说明", "历史与合并", "启动与托盘", "小提示", "关于"):
            item = QListWidgetItem(title)
            item.setSizeHint(QSize(0, 40))
            self.nav.addItem(item)
        outer.addWidget(self.nav)

        self.stack = QStackedWidget()
        self.stack.setObjectName("HelpStack")
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)
        right_layout.addWidget(self.stack, 1)
        footer = QHBoxLayout()
        footer.setContentsMargins(16, 8, 16, 10)
        footer.addStretch(1)
        close_button = QPushButton("关闭")
        close_button.clicked.connect(self.close)
        footer.addWidget(close_button)
        right_layout.addLayout(footer)
        outer.addWidget(right, 1)

        self.stack.addWidget(self._build_usage_page())
        self.stack.addWidget(self._build_history_page())
        self.stack.addWidget(self._build_startup_page())
        self.stack.addWidget(self._build_tips_page())
        self.stack.addWidget(self._build_about_page())

        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)

    # ---- pages ---------------------------------------------------------------
    @staticmethod
    def _page(title: str, subtitle: str = "") -> tuple[QWidget, QVBoxLayout]:
        page = ScrollPage()
        layout = page.layout
        heading = QLabel(title)
        heading.setObjectName("HelpHeading")
        layout.addWidget(heading)
        if subtitle:
            label = QLabel(subtitle)
            label.setObjectName("HintLabel")
            label.setWordWrap(True)
            layout.addWidget(label)
        return page, layout

    def _build_usage_page(self) -> QWidget:
        page, layout = self._page(
            "使用说明",
            "先选目录和关键字，再点“开始搜索”。每次搜索都会保存快照，"
            "并用相同目录、相同关键字的历史结果做变更对比。",
        )
        for text in (
            "1. 选择搜索目录，输入文件名或文件夹名关键字。",
            "2. 在“搜索范围”中选择只搜文件、只搜文件夹，或两者都搜。",
            "3. 结果中的“新增 / 删除 / 修改”表示与上次快照的差异。",
            "4. 双击结果可打开文件或文件夹；右键可复制路径、收藏。",
            "5. 在“搜索记录”中选中分组后，可点“设为定时任务”，任务会绑定该条历史记录。",
            "6. 在“定时任务”标签页为任务单独设置间隔；它在后台只与关联记录对比。",
            "7. 在“收藏夹”标签页可以新建分类、重命名、移动或移除收藏。",
            "8. 快捷键：Ctrl+F 关键字，Ctrl+L 目录，F5 搜索，Esc 停止。",
        ):
            label = QLabel(text)
            label.setObjectName("HelpText")
            label.setWordWrap(True)
            layout.addWidget(label)
        layout.addStretch(1)
        return page

    def _build_history_page(self) -> QWidget:
        page, layout = self._page(
            "历史与合并",
            "相同的搜索目录和关键字会归到同一个“文件夹”分组，展开后可查看每次运行。",
        )
        self.merge_history_checkbox = QCheckBox(
            "合并相同目录与关键字的搜索记录（只保留最新一次快照）"
        )
        self.merge_history_checkbox.setToolTip(
            "开启后，同一文件夹、同一关键字且匹配选项相同时，新的搜索会更新原记录，"
            "而不是新增一条。关闭时每次搜索都会留下一条独立记录。"
        )
        layout.addWidget(self.merge_history_checkbox)

        hint = QLabel(
            "合并只影响数据库中的记录数量，不影响变更对比。关闭合并时，"
            "搜索记录页仍会按目录和关键字把多次运行收进同一个分组，界面不会变得杂乱。"
            "选中分组后可直接“设为定时任务”，每个任务独立设置间隔。"
        )
        hint.setObjectName("HintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        export_row = QHBoxLayout()
        export_row.addWidget(QLabel("需要查看原始数据库？可以先导出一份一致的副本："))
        export_row.addStretch(1)
        export_button = QPushButton("导出数据库副本")
        export_button.clicked.connect(self.window_ref.export_database_copy)
        export_row.addWidget(export_button)
        layout.addLayout(export_row)
        layout.addStretch(1)
        return page

    def _build_startup_page(self) -> QWidget:
        page, layout = self._page(
            "启动与托盘",
            "这些选项只影响当前 Windows 用户，不需要管理员权限，也不会修改系统级设置。",
        )
        self.close_to_tray_checkbox = QCheckBox("关闭窗口时最小化到桌面托盘")
        self.close_to_tray_checkbox.setToolTip(
            "关闭按钮不会退出程序；可通过托盘右键菜单或“文件 → 退出”完全退出。"
        )
        layout.addWidget(self.close_to_tray_checkbox)

        self.autostart_checkbox = QCheckBox("开机自动启动并隐藏到托盘")
        self.autostart_checkbox.setToolTip(
            "仅写入当前用户的开机启动项（HKCU），不需要管理员权限。"
        )
        layout.addWidget(self.autostart_checkbox)

        self.autostart_hint = QLabel("")
        self.autostart_hint.setObjectName("HintLabel")
        self.autostart_hint.setWordWrap(True)
        layout.addWidget(self.autostart_hint)

        hint = QLabel(
            "托盘图标单击或双击可重新打开窗口。关闭到托盘后程序仍会继续执行定时任务，"
            "每个任务独立检查关联搜索的变化，并通过 Windows 通知提醒。"
        )
        hint.setObjectName("HintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch(1)
        return page

    def _build_tips_page(self) -> QWidget:
        page, layout = self._page("小提示")
        for tip in (
            "在“搜索结果”中按住 Ctrl 或 Shift 可多选，再一次收藏多个文件；收藏保存的是副本。",
            "“搜索范围”选择“文件夹”后，结果只显示名称符合关键字的文件夹。",
            "开启“显示文件夹层级”后，结果按搜索目录的相对路径缩进排列，更容易看出结构。",
            "搜索记录按“目录 + 关键字”自动分组，点分组左侧的箭头可以展开每次运行。",
            "在搜索记录中选中分组后点“设为定时任务”，每个任务绑定一条具体历史记录。",
            "定时任务只与它绑定的那条历史记录对比；每次执行后会更新绑定到最新快照。",
            "结果列表、记录列表、收藏列表和任务列表都支持手指上下滑动，也支持鼠标滚轮。",
            "历史数据库位于 C 盘用户目录，不会在程序旁边生成 data 或 runtime 文件夹。",
        ):
            label = QLabel("· " + tip)
            label.setObjectName("HelpText")
            label.setWordWrap(True)
            layout.addWidget(label)
        layout.addStretch(1)
        return page

    def _build_about_page(self) -> QWidget:
        page, layout = self._page(
            "关于",
            "本地优先的文件搜索工具，源码与更新发布在 GitHub。",
        )

        card = QFrame()
        card.setObjectName("AboutCard")
        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(18, 16, 18, 16)
        card_layout.setSpacing(14)

        mark = QLabel("FS")
        mark.setObjectName("AboutMark")
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setFixedSize(58, 58)
        card_layout.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)

        text_column = QVBoxLayout()
        text_column.setSpacing(2)
        name = QLabel("文件搜索")
        name.setObjectName("AboutName")
        text_column.addWidget(name)
        version = QLabel(f"v{__version__}  ·  作者：{AUTHOR_NAME}")
        version.setObjectName("AboutVersion")
        text_column.addWidget(version)
        description = QLabel(
            "本地检索 · 变更追踪 · 文件夹搜索 · 定时任务 · 收藏夹\n"
            "所有数据只保存在本机，不会上传。"
        )
        description.setObjectName("AboutDescription")
        description.setWordWrap(True)
        text_column.addWidget(description)
        card_layout.addLayout(text_column, 1)
        layout.addWidget(card)

        github = QFrame()
        github.setObjectName("GithubCard")
        github_layout = QHBoxLayout(github)
        github_layout.setContentsMargins(16, 14, 14, 14)
        github_layout.setSpacing(12)
        github_text = QVBoxLayout()
        github_text.setSpacing(2)
        github_title = QLabel("GitHub")
        github_title.setObjectName("GithubTitle")
        github_text.addWidget(github_title)
        link = QLabel(
            f'<a href="{GITHUB_URL}" style="color:#58A6FF;text-decoration:none;">'
            f"{GITHUB_DISPLAY}</a>"
        )
        link.setObjectName("GithubUrl")
        link.setTextFormat(Qt.TextFormat.RichText)
        link.setOpenExternalLinks(True)
        link.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction
        )
        link.setToolTip(GITHUB_URL)
        github_text.addWidget(link)
        github_note = QLabel("项目主页 · 版本更新 · 问题反馈")
        github_note.setObjectName("GithubHint")
        github_text.addWidget(github_note)
        github_layout.addLayout(github_text, 1)
        github_button = QPushButton("打开主页")
        github_button.setObjectName("GithubButton")
        github_button.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(GITHUB_URL))
        )
        github_layout.addWidget(github_button)
        layout.addWidget(github)

        self.about_label = QLabel()
        self.about_label.setObjectName("HelpText")
        self.about_label.setWordWrap(True)
        self.about_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.about_label)

        buttons = QHBoxLayout()
        open_data = QPushButton("打开数据目录")
        open_data.clicked.connect(self.window_ref._open_data_directory)
        open_favorites = QPushButton("打开收藏夹目录")
        open_favorites.clicked.connect(self.window_ref._open_favorites_root)
        open_github = QPushButton("访问 GitHub")
        open_github.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(GITHUB_URL))
        )
        buttons.addWidget(open_data)
        buttons.addWidget(open_favorites)
        buttons.addWidget(open_github)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        footer = QLabel(
            "项目地址：" + GITHUB_DISPLAY + "  ·  所有记录与收藏文件只保存在本机。"
        )
        footer.setObjectName("HintLabel")
        footer.setWordWrap(True)
        layout.addWidget(footer)
        layout.addStretch(1)
        return page

    # ---- state ---------------------------------------------------------------
    def refresh(self) -> None:
        window = self.window_ref
        favorites_location = (
            str(window.favorites.root)
            if window.favorites is not None
            else (window._favorites_error or "不可用")
        )
        self.about_label.setText(
            f"历史数据库：{window.database_path}\n"
            f"收藏夹根目录：{favorites_location}\n\n"
            "程序以普通用户权限运行，不会请求管理员权限；"
            "所有记录与收藏文件只保存在本机。"
        )
        self.autostart_hint.setText(self.window_ref._autostart_status)


class MainWindow(QMainWindow):
    def __init__(
        self,
        database_path: str | os.PathLike[str] | None = None,
        settings: QSettings | None = None,
        favorites_root: str | os.PathLike[str] | None = None,
    ) -> None:
        super().__init__()
        explicit_database = database_path is not None
        self.database_path = Path(database_path) if database_path else default_database_path()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.database = HistoryDatabase(self.database_path)
        self.settings = (
            settings if settings is not None else QSettings("FileSearcher", "FileSearcher")
        )

        self.worker: SearchWorker | None = None
        self._task_worker: SearchWorker | None = None
        self._task_running_id: int | None = None
        self._scheduled_tasks: dict[int, ScheduledTaskRecord] = {}
        self._scheduled_runs: dict[int, ScheduledTaskRunRecord] = {}
        self._is_searching = False
        self._terminal_received = False
        self._viewing_record_id: int | None = None
        self._history_records: dict[int, SearchRecordSummary] = {}
        self._history_total = 0
        self._history_limit = 600
        self._history_groups: list[HistoryGroup] = []
        self._expanded_groups: set[str] = set()
        self._empty_message = "输入关键字并开始搜索"
        self._live_counts = self._empty_counts()
        self._shortcuts: list[QShortcut] = []
        self._did_initial_show_refresh = False
        self._really_quit = False
        self._tray_notice_shown = False
        self._syncing_toggles = False
        self._restoring_settings = False
        self._autostart_status = ""
        self._last_schedule_summary: SearchSummary | None = None
        self._last_schedule_error = ""

        self.tray_icon: QSystemTrayIcon | None = None
        self.tray_autostart_action: QAction | None = None
        self.tray_close_action: QAction | None = None
        self.menu_autostart_action: QAction | None = None
        self.menu_close_to_tray_action: QAction | None = None

        self._favorite_folders: dict[int, FavoriteFolderRecord] = {}
        self._favorite_files: dict[int, FavoriteFileRecord] = {}
        self._favorites_error = ""

        configured_root = (
            str(favorites_root)
            if favorites_root
            else (self.settings.value("favorites/root", "", type=str) or "").strip()
        )
        if configured_root:
            configured_path = Path(
                os.path.expandvars(os.path.expanduser(configured_root))
            )
            if not is_writable_directory(configured_path):
                configured_root = str(default_favorites_directory())
        if not configured_root:
            configured_root = str(
                self.database_path.parent / "Favorites"
                if explicit_database
                else default_favorites_directory()
            )
        self.favorites: FavoritesManager | None
        try:
            self.favorites = FavoritesManager(self.database, configured_root)
        except FavoritesError as exc:
            self.favorites = None
            self._favorites_error = str(exc)

        self._build_ui()
        self._restore_settings()
        self._sync_autostart_state()
        self._setup_tray()
        self._refresh_history()
        self._refresh_favorites_folders()
        self._refresh_scheduled_tasks()
        self._refresh_scheduled_task_runs()
        self._update_counts()
        self._update_result_count()
        self._update_history_actions()
        self._setup_task_polling()
        self.status_label.setText(
            "就绪。输入关键字后开始搜索；每次搜索会自动保存到本地历史。"
        )

    # ------------------------------------------------------------------ UI ---
    @staticmethod
    def _empty_counts() -> dict[str, int]:
        return {
            "first": 0,
            "new": 0,
            "deleted": 0,
            "modified": 0,
            "unchanged": 0,
            "total": 0,
        }

    def _build_ui(self) -> None:
        self.setWindowTitle(f"文件搜索 - 历史记录与变更追踪 - 作者：{AUTHOR_NAME}")
        self.setWindowIcon(build_app_icon())
        screen = QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            width = max(760, min(1280, available.width() - 30))
            height = max(440, min(820, available.height() - 30))
        else:
            width, height = 1280, 820
        self.resize(width, height)
        self.setMinimumSize(760, 440)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        central = QWidget()
        central.setObjectName("CentralWidget")
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(18, 12, 18, 10)
        root_layout.setSpacing(8)

        root_layout.addLayout(self._build_header())

        self.tabs = QTabWidget()
        self.tabs.setObjectName("MainTabs")
        self.tabs.setDocumentMode(True)
        self.tabs.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.settings_tab = self._build_settings_tab()
        self.results_tab = self._build_results_tab()
        self.history_tab = self._build_history_tab()
        self.favorites_tab = self._build_favorites_tab()
        self.schedule_tab = self._build_schedule_tab()
        self.schedule_runs_tab = self._build_schedule_runs_tab()
        self.tabs.addTab(self.settings_tab, "搜索设置")
        self.tabs.addTab(self.results_tab, "搜索结果")
        self.tabs.addTab(self.history_tab, "搜索记录")
        self.tabs.addTab(self.favorites_tab, "收藏夹")
        self.tabs.addTab(self.schedule_tab, "定时任务")
        self.tabs.addTab(self.schedule_runs_tab, "定时任务记录")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root_layout.addWidget(self.tabs, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setVisible(False)
        root_layout.addWidget(self.progress_bar)

        root_layout.addLayout(self._build_notice_bar())
        root_layout.addLayout(self._build_footer())

        self.setCentralWidget(central)
        self._build_menu()
        self._install_shortcuts()

        # Behaviour switches live in the help dialog.  It is created eagerly so
        # the switches keep their state, but stays hidden until requested.
        self.help_dialog = HelpDialog(self)
        self.merge_history_checkbox = self.help_dialog.merge_history_checkbox
        self.close_to_tray_checkbox = self.help_dialog.close_to_tray_checkbox
        self.autostart_checkbox = self.help_dialog.autostart_checkbox
        self.autostart_hint = self.help_dialog.autostart_hint
        self.help_dialog.hide()
        self.merge_history_checkbox.toggled.connect(self._save_settings)
        self.close_to_tray_checkbox.toggled.connect(self._on_close_to_tray_toggled)
        self.autostart_checkbox.toggled.connect(self._on_autostart_toggled)

    def _build_header(self) -> QHBoxLayout:
        header = QHBoxLayout()
        header.setSpacing(10)

        mark = QLabel("FS")
        mark.setObjectName("AppMark")
        mark.setFixedSize(38, 38)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(mark)

        title_column = QVBoxLayout()
        title_column.setSpacing(0)
        title = QLabel("文件搜索")
        title.setObjectName("TitleLabel")
        subtitle = QLabel("本地检索 · 变更追踪 · 收藏与定时提醒")
        subtitle.setObjectName("SubtitleLabel")
        title_column.addWidget(title)
        title_column.addWidget(subtitle)
        header.addLayout(title_column)
        header.addStretch(1)

        self.help_button = QPushButton("帮助")
        self.help_button.setObjectName("GhostButton")
        self.help_button.setToolTip("使用说明、历史规则、启动与托盘设置、小提示")
        self.help_button.clicked.connect(lambda: self.open_help(0))
        header.addWidget(self.help_button)

        self.data_directory_button = QPushButton("数据目录")
        self.data_directory_button.setObjectName("GhostButton")
        self.data_directory_button.setToolTip(f"历史数据库位置：{self.database_path}")
        self.data_directory_button.clicked.connect(self._open_data_directory)
        header.addWidget(self.data_directory_button)

        self.more_button = QToolButton()
        self.more_button.setText("更多")
        self.more_button.setObjectName("MoreButton")
        self.more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        more_menu = QMenu(self.more_button)
        export_action = more_menu.addAction("导出数据库副本")
        export_action.triggered.connect(self.export_database_copy)
        open_fav_action = more_menu.addAction("打开收藏夹目录")
        open_fav_action.triggered.connect(self._open_favorites_root)
        more_menu.addSeparator()
        quit_action = more_menu.addAction("退出")
        quit_action.triggered.connect(self._quit_application)
        self.more_button.setMenu(more_menu)
        header.addWidget(self.more_button)
        return header

    def _build_settings_tab(self) -> QWidget:
        page = ScrollPage()
        layout = page.layout
        layout.addWidget(self._build_search_card())

        version_label = QLabel(
            f"v{__version__}  ·  作者：{AUTHOR_NAME}  ·  普通用户权限运行"
        )
        version_label.setObjectName("HintLabel")
        version_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        layout.addWidget(version_label)
        layout.addStretch(1)
        return page

    def _build_search_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("SearchCard")
        grid = QGridLayout(card)
        grid.setContentsMargins(18, 16, 18, 14)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 3)
        grid.setColumnStretch(2, 2)
        grid.setColumnStretch(3, 1)

        root_label = QLabel("搜索目录")
        root_label.setObjectName("FieldLabel")
        self.root_edit = QLineEdit()
        self.root_edit.setPlaceholderText("选择或输入要搜索的文件夹路径")
        self.root_edit.setClearButtonEnabled(True)
        self.root_edit.setMinimumWidth(220)
        root_label.setBuddy(self.root_edit)
        grid.addWidget(root_label, 0, 0)
        grid.addWidget(self.root_edit, 0, 1, 1, 3)

        query_label = QLabel("文件名")
        query_label.setObjectName("FieldLabel")
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText(
            "输入文件名关键字；通配符模式支持 * 和 ?，正则模式按名称匹配"
        )
        self.query_edit.setClearButtonEnabled(True)
        self.query_edit.setMinimumWidth(220)
        query_label.setBuddy(self.query_edit)
        self.mode_combo = QComboBox()
        for mode_value, label in MODE_ITEMS:
            self.mode_combo.addItem(label, mode_value)
        self.mode_combo.setMinimumWidth(128)
        self.mode_combo.setMaximumWidth(190)
        self.mode_combo.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
        )
        grid.addWidget(query_label, 1, 0)
        grid.addWidget(self.query_edit, 1, 1)
        grid.addWidget(self.mode_combo, 1, 2)

        target_label = QLabel("搜索范围")
        target_label.setObjectName("FieldLabel")
        self.target_combo = QComboBox()
        for value, label in TARGET_ITEMS:
            self.target_combo.addItem(label, value)
        self.target_combo.setMinimumWidth(128)
        self.target_combo.setMaximumWidth(190)
        self.target_combo.setToolTip(
            "只搜文件、只搜文件夹，或同时显示文件和文件夹；选择文件夹后结果都是文件夹。"
        )
        self.target_combo.currentIndexChanged.connect(self._on_target_changed)
        grid.addWidget(target_label, 2, 0)

        options_row = QHBoxLayout()
        options_row.setSpacing(14)
        options_row.addWidget(self.target_combo)
        options_row.addSpacing(12)
        self.case_checkbox = QCheckBox("区分大小写")
        self.case_checkbox.setToolTip("关闭时按 Windows 习惯进行不区分大小写的匹配")
        self.hidden_checkbox = QCheckBox("包含隐藏/系统")
        self.hidden_checkbox.setToolTip("默认跳过隐藏目录、系统目录和点开头目录，速度更快")
        self.folders_checkbox = QCheckBox("同时匹配文件夹名")
        self.folders_checkbox.setToolTip(
            "兼容开关：勾选等同于搜索范围为“文件和文件夹”。"
        )
        self.folders_checkbox.setVisible(False)
        self.folders_checkbox.toggled.connect(self._on_folders_checkbox_toggled)
        options_row.addWidget(self.case_checkbox)
        options_row.addWidget(self.hidden_checkbox)
        options_row.addWidget(self.folders_checkbox)
        options_row.addStretch(1)
        grid.addLayout(options_row, 2, 1, 1, 3)

        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        self.browse_button = QPushButton("选择目录")
        self.browse_button.clicked.connect(self._choose_directory)
        self.search_button = QPushButton("开始搜索")
        self.search_button.setObjectName("PrimaryButton")
        self.search_button.setMinimumWidth(100)
        self.search_button.clicked.connect(self.start_search)
        self.stop_button = QPushButton("停止")
        self.stop_button.setObjectName("StopButton")
        self.stop_button.setEnabled(False)
        self.stop_button.setMinimumWidth(66)
        self.stop_button.clicked.connect(self.stop_search)
        button_row.addStretch(1)
        button_row.addWidget(self.browse_button)
        button_row.addWidget(self.search_button)
        button_row.addWidget(self.stop_button)
        grid.addLayout(button_row, 3, 0, 1, 4)

        self.search_hint = QLabel(
            "当前目录内的同关键字历史会被合并对比；历史中有但本次未找到的文件会标为已删除。"
        )
        self.search_hint.setObjectName("HintLabel")
        self.search_hint.setWordWrap(True)
        grid.addWidget(self.search_hint, 4, 0, 1, 4)

        self.root_edit.returnPressed.connect(self.start_search)
        self.query_edit.returnPressed.connect(self.start_search)
        return card

    def _build_schedule_tab(self) -> QWidget:
        page = PlainPage()
        layout = page.layout

        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel("定时任务")
        title.setObjectName("PanelTitle")
        self.schedule_count_badge = QLabel("0 个任务")
        self.schedule_count_badge.setObjectName("CountBadge")
        header.addWidget(title)
        header.addWidget(self.schedule_count_badge)
        header.addStretch(1)
        layout.addLayout(header)

        hint = QLabel(
            "每个任务必须关联一条具体的搜索记录：先在“搜索记录”中选中分组或运行记录，"
            "点“设为定时任务”，再为该任务单独设置间隔。任务到点后只与它关联的那条"
            "历史记录对比，并原地更新这条历史；发现新增、删除或修改时通过 Windows "
            "通知提醒；任务之间互不影响，也不会打断手动搜索。"
        )
        hint.setObjectName("HintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.schedule_list = QTableWidget(0, 6)
        self.schedule_list.setHorizontalHeaderLabels(
            ("任务", "关联记录", "搜索目录", "间隔", "上次运行", "最近状态")
        )
        self.schedule_list.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.schedule_list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.schedule_list.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.schedule_list.setAlternatingRowColors(True)
        self.schedule_list.setShowGrid(False)
        self.schedule_list.setMinimumHeight(180)
        self.schedule_list.verticalHeader().setVisible(False)
        self.schedule_list.verticalHeader().setDefaultSectionSize(34)
        self.schedule_list.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        schedule_header = self.schedule_list.horizontalHeader()
        schedule_header.setMinimumSectionSize(56)
        schedule_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        schedule_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        schedule_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        schedule_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        schedule_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        schedule_header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.schedule_list.setColumnWidth(0, 180)
        self.schedule_list.setColumnWidth(1, 84)
        self.schedule_list.setColumnWidth(3, 80)
        self.schedule_list.setColumnWidth(4, 135)
        self.schedule_list.setColumnWidth(5, 195)
        self.schedule_list.itemSelectionChanged.connect(
            self._on_schedule_selection_changed
        )
        enable_kinetic_scrolling(self.schedule_list)

        self.schedule_empty_label = QLabel(
            "还没有定时任务。\n先在“搜索记录”中选中一个搜索分组或运行记录，"
            "再点击“设为定时任务”。每个任务都会绑定那一条具体历史记录。"
        )
        self.schedule_empty_label.setObjectName("HintLabel")
        self.schedule_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.schedule_empty_label.setWordWrap(True)

        self.schedule_stack = QStackedWidget()
        self.schedule_stack.addWidget(self.schedule_list)
        self.schedule_stack.addWidget(self.schedule_empty_label)
        layout.addWidget(self.schedule_stack, 1)

        interval_row = QHBoxLayout()
        interval_row.setSpacing(8)
        interval_row.addWidget(QLabel("选中任务每"))
        self.schedule_interval_spin = QSpinBox()
        self.schedule_interval_spin.setRange(1, 720)
        self.schedule_interval_spin.setValue(30)
        self.schedule_interval_spin.setSuffix(" 分钟")
        self.schedule_interval_spin.setMinimumWidth(110)
        interval_row.addWidget(self.schedule_interval_spin)
        interval_row.addWidget(QLabel("搜索一次"))
        self.schedule_apply_interval_button = QPushButton("应用间隔")
        self.schedule_apply_interval_button.clicked.connect(
            self._on_schedule_interval_apply
        )
        interval_row.addWidget(self.schedule_apply_interval_button)
        interval_row.addStretch(1)
        self.schedule_add_hint = QLabel("请在“搜索记录”中创建任务")
        self.schedule_add_hint.setObjectName("HintLabel")
        interval_row.addWidget(self.schedule_add_hint)
        layout.addLayout(interval_row)

        buttons = QHBoxLayout()
        buttons.setSpacing(7)
        self.schedule_history_button = QPushButton("从选中历史创建")
        self.schedule_history_button.clicked.connect(self._on_schedule_add_history)
        self.schedule_run_button = QPushButton("立即执行")
        self.schedule_run_button.clicked.connect(self._on_schedule_run_now)
        self.schedule_toggle_button = QPushButton("停用")
        self.schedule_toggle_button.clicked.connect(self._on_schedule_toggle)
        self.schedule_delete_button = QPushButton("删除任务")
        self.schedule_delete_button.setObjectName("DangerButton")
        self.schedule_delete_button.clicked.connect(self._on_schedule_delete)
        for button in (
            self.schedule_history_button,
            self.schedule_run_button,
            self.schedule_toggle_button,
            self.schedule_delete_button,
        ):
            button.setMinimumHeight(32)
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.schedule_status_label = QLabel("")
        self.schedule_status_label.setObjectName("HintLabel")
        self.schedule_status_label.setWordWrap(True)
        layout.addWidget(self.schedule_status_label)
        return page

    def _build_schedule_runs_tab(self) -> QWidget:
        page = PlainPage()
        layout = page.layout

        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel("定时任务记录")
        title.setObjectName("PanelTitle")
        self.schedule_runs_count_badge = QLabel("0 条")
        self.schedule_runs_count_badge.setObjectName("CountBadge")
        header.addWidget(title)
        header.addWidget(self.schedule_runs_count_badge)
        header.addStretch(1)
        layout.addLayout(header)

        hint = QLabel(
            "每次定时任务执行都会在这里留下一条记录，包括执行时间、任务、结果数量、"
            "变化数量和状态。双击可打开对应的搜索结果快照。"
        )
        hint.setObjectName("HintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.schedule_runs_list = QTableWidget(0, 6)
        self.schedule_runs_list.setHorizontalHeaderLabels(
            ("执行时间", "任务", "搜索目录", "结果", "变化", "状态")
        )
        self.schedule_runs_list.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.schedule_runs_list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.schedule_runs_list.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.schedule_runs_list.setAlternatingRowColors(True)
        self.schedule_runs_list.setShowGrid(False)
        self.schedule_runs_list.setMinimumHeight(180)
        self.schedule_runs_list.verticalHeader().setVisible(False)
        self.schedule_runs_list.verticalHeader().setDefaultSectionSize(34)
        self.schedule_runs_list.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        runs_header = self.schedule_runs_list.horizontalHeader()
        runs_header.setMinimumSectionSize(56)
        runs_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        runs_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        runs_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        runs_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        runs_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        runs_header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.schedule_runs_list.setColumnWidth(0, 172)
        self.schedule_runs_list.setColumnWidth(1, 180)
        self.schedule_runs_list.setColumnWidth(3, 70)
        self.schedule_runs_list.setColumnWidth(4, 70)
        self.schedule_runs_list.setColumnWidth(5, 200)
        self.schedule_runs_list.itemSelectionChanged.connect(
            self._update_schedule_run_actions
        )
        self.schedule_runs_list.doubleClicked.connect(
            self._on_schedule_run_double_clicked
        )
        enable_kinetic_scrolling(self.schedule_runs_list)

        self.schedule_runs_empty_label = QLabel(
            "还没有定时任务执行记录。\n在“定时任务”中点击“立即执行”，"
            "或等待任务到点自动运行后，记录会出现在这里。"
        )
        self.schedule_runs_empty_label.setObjectName("HintLabel")
        self.schedule_runs_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.schedule_runs_empty_label.setWordWrap(True)

        self.schedule_runs_stack = QStackedWidget()
        self.schedule_runs_stack.addWidget(self.schedule_runs_list)
        self.schedule_runs_stack.addWidget(self.schedule_runs_empty_label)
        layout.addWidget(self.schedule_runs_stack, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(7)
        self.schedule_run_view_button = QPushButton("查看对应结果")
        self.schedule_run_view_button.clicked.connect(self._view_selected_schedule_run)
        self.schedule_run_delete_button = QPushButton("删除选中")
        self.schedule_run_delete_button.setObjectName("DangerButton")
        self.schedule_run_delete_button.clicked.connect(self._delete_selected_schedule_run)
        self.schedule_runs_clear_button = QPushButton("清空记录")
        self.schedule_runs_clear_button.setObjectName("DangerButton")
        self.schedule_runs_clear_button.clicked.connect(self._clear_schedule_runs)
        for button in (
            self.schedule_run_view_button,
            self.schedule_run_delete_button,
            self.schedule_runs_clear_button,
        ):
            button.setMinimumHeight(32)
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        return page

    def _refresh_scheduled_task_runs(self, select_id: int | None = None) -> None:
        try:
            runs = self.database.list_scheduled_task_runs()
        except Exception as exc:
            self._show_error("读取定时任务记录失败", str(exc))
            return
        self._scheduled_runs = {run.id: run for run in runs}
        if not hasattr(self, "schedule_runs_list"):
            return
        table = self.schedule_runs_list
        table.blockSignals(True)
        table.setRowCount(0)
        target_row: int | None = None
        for run in runs:
            row = table.rowCount()
            table.insertRow(row)
            time_item = QTableWidgetItem(display_datetime(run.run_at))
            task_item = QTableWidgetItem(run.task_query)
            task_item.setToolTip(
                f"任务 #{run.task_id if run.task_id is not None else '-'}\n"
                f"关键字：{run.task_query}\n目录：{run.task_root}"
            )
            task_item.setData(Qt.ItemDataRole.UserRole, run.id)
            directory_item = QTableWidgetItem(run.task_root)
            directory_item.setToolTip(run.task_root)
            result_item = QTableWidgetItem(f"{run.result_count} 条")
            result_item.setTextAlignment(
                Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
            )
            if run.change_count:
                change_text = (
                    f"+{run.new_count} -{run.deleted_count} ~{run.modified_count}"
                )
            else:
                change_text = "无变化"
            change_item = QTableWidgetItem(change_text)
            change_item.setTextAlignment(
                Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
            )
            status_item = QTableWidgetItem(run.status)
            status_item.setForeground(
                QColor("#15803D" if run.change_count else "#64748B")
            )
            for column, item in enumerate(
                (
                    time_item,
                    task_item,
                    directory_item,
                    result_item,
                    change_item,
                    status_item,
                )
            ):
                table.setItem(row, column, item)
            if select_id is not None and run.id == select_id:
                target_row = row
        table.blockSignals(False)

        self.schedule_runs_count_badge.setText(f"{len(runs):,} 条")
        self.schedule_runs_stack.setCurrentWidget(
            self.schedule_runs_list if runs else self.schedule_runs_empty_label
        )
        if target_row is not None:
            table.selectRow(target_row)
        elif runs and table.currentRow() < 0:
            table.selectRow(0)
        self._update_schedule_run_actions()

    def _selected_schedule_run(self) -> ScheduledTaskRunRecord | None:
        if not hasattr(self, "schedule_runs_list"):
            return None
        row = self.schedule_runs_list.currentRow()
        if row < 0:
            return None
        item = self.schedule_runs_list.item(row, 0)
        if item is None:
            return None
        # The run id is stored on the task cell.
        for column in range(self.schedule_runs_list.columnCount()):
            cell = self.schedule_runs_list.item(row, column)
            if cell is not None and cell.data(Qt.ItemDataRole.UserRole) is not None:
                try:
                    return self._scheduled_runs.get(
                        int(cell.data(Qt.ItemDataRole.UserRole))
                    )
                except (TypeError, ValueError):
                    return None
        return None

    def _update_schedule_run_actions(self) -> None:
        if not hasattr(self, "schedule_run_view_button"):
            return
        run = self._selected_schedule_run()
        has_run = run is not None
        self.schedule_run_view_button.setEnabled(
            has_run and run.record_id is not None
        )
        self.schedule_run_delete_button.setEnabled(has_run)
        self.schedule_runs_clear_button.setEnabled(
            bool(self._scheduled_runs)
        )

    def _view_selected_schedule_run(self) -> None:
        run = self._selected_schedule_run()
        if run is None or run.record_id is None:
            return
        self._load_history_record(run.record_id)

    def _on_schedule_run_double_clicked(self, index) -> None:
        if not index.isValid():
            return
        self.schedule_runs_list.selectRow(index.row())
        self._view_selected_schedule_run()

    def _delete_selected_schedule_run(self) -> None:
        run = self._selected_schedule_run()
        if run is None:
            return
        if not self._confirm(
            "删除定时任务记录",
            f"确定删除 {display_datetime(run.run_at)} 的这条执行记录吗？\n\n"
            "对应的搜索快照不会被删除。",
            "删除记录",
        ):
            return
        try:
            self.database.delete_scheduled_task_run(run.id)
        except Exception as exc:
            self._show_error("删除记录失败", str(exc))
            return
        self._refresh_scheduled_task_runs()
        self.status_label.setText("定时任务记录已删除。")

    def _clear_schedule_runs(self) -> None:
        if not self._scheduled_runs:
            return
        if not self._confirm(
            "清空定时任务记录",
            f"确定清空全部 {len(self._scheduled_runs):,} 条定时任务执行记录吗？\n\n"
            "对应的搜索快照不会被删除。",
            "清空记录",
        ):
            return
        try:
            removed = self.database.clear_scheduled_task_runs()
        except Exception as exc:
            self._show_error("清空记录失败", str(exc))
            return
        self._refresh_scheduled_task_runs()
        self.status_label.setText(f"已清空 {removed:,} 条定时任务记录。")

    def _build_results_tab(self) -> QWidget:
        page = PlainPage()
        layout = page.layout

        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel("搜索结果")
        title.setObjectName("PanelTitle")
        self.result_count_badge = QLabel("共 0 条")
        self.result_count_badge.setObjectName("CountBadge")
        header.addWidget(title)
        header.addWidget(self.result_count_badge)
        header.addStretch(1)
        self.hierarchy_checkbox = QCheckBox("显示文件夹层级")
        self.hierarchy_checkbox.setToolTip(
            "开启后，所在目录按搜索目录的相对层级缩进显示，便于观察目录结构。"
        )
        self.hierarchy_checkbox.toggled.connect(self._on_hierarchy_toggled)
        header.addWidget(self.hierarchy_checkbox)
        layout.addLayout(header)

        layout.addLayout(self._build_stats_row())

        self.comparison_label = QLabel(
            "尚未进行搜索。完成搜索后，这里会显示本次搜索合并了哪些历史记录。"
        )
        self.comparison_label.setObjectName("ComparisonLabel")
        self.comparison_label.setWordWrap(True)
        layout.addWidget(self.comparison_label)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        self.result_filter_edit = QLineEdit()
        self.result_filter_edit.setObjectName("FilterEdit")
        self.result_filter_edit.setPlaceholderText("筛选名称或路径")
        self.result_filter_edit.setClearButtonEnabled(True)
        self.result_filter_edit.setMinimumWidth(150)
        self.result_filter_edit.textChanged.connect(self._schedule_result_filter)
        self.folder_filter_edit = QLineEdit()
        self.folder_filter_edit.setObjectName("FilterEdit")
        self.folder_filter_edit.setPlaceholderText("按文件夹名筛选")
        self.folder_filter_edit.setClearButtonEnabled(True)
        self.folder_filter_edit.setMinimumWidth(130)
        self.folder_filter_edit.textChanged.connect(self._schedule_result_filter)
        self.status_filter_combo = QComboBox()
        self.status_filter_combo.setObjectName("FilterCombo")
        self.status_filter_combo.setMinimumWidth(112)
        for value, label in STATUS_FILTER_ITEMS:
            self.status_filter_combo.addItem(label, value)
        self.status_filter_combo.currentIndexChanged.connect(self._apply_result_filters)
        filter_row.addWidget(self.result_filter_edit, 1)
        filter_row.addWidget(self.folder_filter_edit, 1)
        filter_row.addWidget(self.status_filter_combo)
        layout.addLayout(filter_row)

        self.results_model = ResultsTableModel(self)
        self.results_table = ResultsTable()
        self.results_table.setModel(self.results_model)
        self.results_table.setMinimumHeight(160)
        table_header = self.results_table.horizontalHeader()
        table_header.setMinimumSectionSize(56)
        table_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        table_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        table_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        table_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        table_header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.results_table.setColumnWidth(0, 86)
        self.results_table.setColumnWidth(2, 64)
        self.results_table.setColumnWidth(3, 260)
        self.results_table.setColumnWidth(4, 82)
        self.results_table.setColumnWidth(5, 132)
        self.results_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.results_table.customContextMenuRequested.connect(self._show_result_context_menu)
        self.results_table.doubleClicked.connect(self._on_result_double_clicked)
        enable_kinetic_scrolling(self.results_table)
        layout.addWidget(self.results_table, 1)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.favorite_selection_button = QPushButton("收藏选中文件")
        self.favorite_selection_button.setObjectName("PrimaryButton")
        self.favorite_selection_button.clicked.connect(self._favorite_selected_results)
        self.open_selection_button = QPushButton("打开")
        self.open_selection_button.clicked.connect(self._open_selected_result)
        self.open_result_folder_button = QPushButton("打开所在文件夹")
        self.open_result_folder_button.clicked.connect(self._open_selected_result_folder)
        self.copy_result_path_button = QPushButton("复制路径")
        self.copy_result_path_button.clicked.connect(self._copy_selected_result_path)
        for button in (
            self.favorite_selection_button,
            self.open_selection_button,
            self.open_result_folder_button,
            self.copy_result_path_button,
        ):
            button.setMinimumHeight(32)
            actions.addWidget(button)
        actions.addStretch(1)
        layout.addLayout(actions)

        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(160)
        self._filter_timer.timeout.connect(self._apply_result_filters)
        return page

    def _build_stats_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)
        self.stat_values: dict[str, QLabel] = {}
        for key, label_text, color, background, border in STAT_CARDS:
            pill = QFrame()
            pill.setObjectName("StatPill")
            pill.setStyleSheet(
                f"QFrame#StatPill {{ background: {background}; border: 1px solid {border};"
                " border-radius: 11px; }"
            )
            pill_layout = QHBoxLayout(pill)
            pill_layout.setContentsMargins(9, 2, 9, 2)
            pill_layout.setSpacing(5)
            name_label = QLabel(label_text)
            name_label.setObjectName("StatPillName")
            name_label.setStyleSheet(f"color: {color};")
            value_label = QLabel("0")
            value_label.setObjectName("StatPillValue")
            value_label.setStyleSheet(f"color: {color};")
            pill_layout.addWidget(name_label)
            pill_layout.addWidget(value_label)
            self.stat_values[key] = value_label
            row.addWidget(pill)
        row.addStretch(1)
        return row

    def _build_history_tab(self) -> QWidget:
        page = PlainPage()
        layout = page.layout

        header = QHBoxLayout()
        title = QLabel("搜索记录")
        title.setObjectName("PanelTitle")
        self.history_count_badge = QLabel("0 组")
        self.history_count_badge.setObjectName("CountBadge")
        header.addWidget(title)
        header.addWidget(self.history_count_badge)
        header.addStretch(1)
        self.load_more_history_button = QPushButton("加载更多")
        self.load_more_history_button.setObjectName("GhostButton")
        self.load_more_history_button.setVisible(False)
        self.load_more_history_button.clicked.connect(self._load_more_history)
        header.addWidget(self.load_more_history_button)
        layout.addLayout(header)

        hint = QLabel(
            "相同的搜索目录和关键字会自动归入同一个分组。点击分组左侧箭头可展开每次运行；"
            "双击运行记录可查看当时的快照。"
        )
        hint.setObjectName("HintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.history_list = QListWidget()
        self.history_list.setObjectName("HistoryList")
        self.history_list.setWordWrap(False)
        self.history_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.history_list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.history_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.history_list.itemSelectionChanged.connect(self._update_history_actions)
        self.history_list.itemDoubleClicked.connect(self._on_history_double_clicked)
        self.history_list.setMinimumHeight(160)
        enable_kinetic_scrolling(self.history_list)

        self.history_empty_label = QLabel(
            "还没有搜索记录。\n完成第一次搜索后，记录会出现在这里。"
        )
        self.history_empty_label.setObjectName("HintLabel")
        self.history_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.history_empty_label.setWordWrap(True)

        self.history_stack = QStackedWidget()
        self.history_stack.addWidget(self.history_list)
        self.history_stack.addWidget(self.history_empty_label)
        layout.addWidget(self.history_stack, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(7)
        self.view_history_button = QPushButton("查看选中")
        self.schedule_selected_history_button = QPushButton("设为定时任务")
        self.schedule_selected_history_button.setObjectName("GhostButton")
        self.schedule_selected_history_button.clicked.connect(
            self._on_schedule_add_history
        )
        self.delete_history_button = QPushButton("删除选中")
        self.delete_history_button.setObjectName("DangerButton")
        self.clear_history_button = QPushButton("清空记录")
        self.clear_history_button.setObjectName("DangerButton")
        for button in (
            self.view_history_button,
            self.schedule_selected_history_button,
            self.delete_history_button,
            self.clear_history_button,
        ):
            button.setMinimumHeight(32)
            buttons.addWidget(button)
        self.view_history_button.clicked.connect(self._load_selected_history)
        self.delete_history_button.clicked.connect(self._delete_selected_history)
        self.clear_history_button.clicked.connect(self.clear_history)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        return page

    def _build_favorites_tab(self) -> QWidget:
        page = PlainPage()
        layout = page.layout

        header = QHBoxLayout()
        title = QLabel("收藏夹")
        title.setObjectName("PanelTitle")
        self.favorite_count_badge = QLabel("0 个文件")
        self.favorite_count_badge.setObjectName("CountBadge")
        header.addWidget(title)
        header.addWidget(self.favorite_count_badge)
        header.addStretch(1)
        layout.addLayout(header)

        path_row = QHBoxLayout()
        path_row.setSpacing(8)
        path_label = QLabel("收藏根目录")
        path_label.setObjectName("FieldLabel")
        path_label.setMinimumWidth(72)
        self.favorites_root_edit = QLineEdit()
        self.favorites_root_edit.setClearButtonEnabled(True)
        self.favorites_root_edit.setReadOnly(False)
        self.favorites_browse_button = QPushButton("选择")
        self.favorites_browse_button.clicked.connect(self._browse_favorites_root)
        self.favorites_apply_button = QPushButton("应用并迁移")
        self.favorites_apply_button.setObjectName("PrimaryButton")
        self.favorites_apply_button.clicked.connect(self._apply_favorites_root)
        self.favorites_open_button = QPushButton("打开")
        self.favorites_open_button.setObjectName("GhostButton")
        self.favorites_open_button.clicked.connect(self._open_favorites_root)
        path_row.addWidget(path_label)
        path_row.addWidget(self.favorites_root_edit, 1)
        path_row.addWidget(self.favorites_browse_button)
        path_row.addWidget(self.favorites_apply_button)
        path_row.addWidget(self.favorites_open_button)
        layout.addLayout(path_row)

        path_hint = QLabel(
            "收藏文件会复制到这里，原文件保持不变。修改根目录后，已有收藏文件会全部迁移到新位置。"
        )
        path_hint.setObjectName("HintLabel")
        path_hint.setWordWrap(True)
        layout.addWidget(path_hint)

        self.favorites_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.favorites_splitter.setHandleWidth(10)
        self.favorites_splitter.setChildrenCollapsible(False)

        folders_panel = QFrame()
        folders_panel.setObjectName("Panel")
        folders_panel.setMinimumWidth(180)
        folders_layout = QVBoxLayout(folders_panel)
        folders_layout.setContentsMargins(12, 12, 12, 10)
        folders_layout.setSpacing(8)
        folders_title = QLabel("收藏夹分类")
        folders_title.setObjectName("PanelTitle")
        folders_layout.addWidget(folders_title)
        self.favorites_folder_list = QListWidget()
        self.favorites_folder_list.setObjectName("HistoryList")
        self.favorites_folder_list.setVerticalScrollMode(
            QListWidget.ScrollMode.ScrollPerPixel
        )
        self.favorites_folder_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.favorites_folder_list.itemSelectionChanged.connect(
            self._on_favorite_folder_selected
        )
        enable_kinetic_scrolling(self.favorites_folder_list)
        folders_layout.addWidget(self.favorites_folder_list, 1)
        folder_buttons = QHBoxLayout()
        folder_buttons.setSpacing(6)
        self.new_favorite_folder_button = QPushButton("新建")
        self.rename_favorite_folder_button = QPushButton("重命名")
        self.delete_favorite_folder_button = QPushButton("删除")
        self.delete_favorite_folder_button.setObjectName("DangerButton")
        self.new_favorite_folder_button.clicked.connect(self._create_favorite_folder)
        self.rename_favorite_folder_button.clicked.connect(self._rename_favorite_folder)
        self.delete_favorite_folder_button.clicked.connect(self._delete_favorite_folder)
        for button in (
            self.new_favorite_folder_button,
            self.rename_favorite_folder_button,
            self.delete_favorite_folder_button,
        ):
            button.setMinimumHeight(31)
            folder_buttons.addWidget(button)
        folders_layout.addLayout(folder_buttons)

        files_panel = QFrame()
        files_panel.setObjectName("Panel")
        files_layout = QVBoxLayout(files_panel)
        files_layout.setContentsMargins(12, 12, 12, 10)
        files_layout.setSpacing(8)
        self.favorite_files_title = QLabel("收藏的文件")
        self.favorite_files_title.setObjectName("PanelTitle")
        files_layout.addWidget(self.favorite_files_title)
        self.favorite_files_table = QTableWidget(0, 5)
        self.favorite_files_table.setHorizontalHeaderLabels(
            ("文件名", "收藏夹", "大小", "收藏时间", "原始位置")
        )
        self.favorite_files_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.favorite_files_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.favorite_files_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.favorite_files_table.setAlternatingRowColors(True)
        self.favorite_files_table.setShowGrid(False)
        self.favorite_files_table.setMinimumHeight(150)
        self.favorite_files_table.verticalHeader().setVisible(False)
        self.favorite_files_table.verticalHeader().setDefaultSectionSize(34)
        self.favorite_files_table.setVerticalScrollMode(
            QTableWidget.ScrollMode.ScrollPerPixel
        )
        enable_kinetic_scrolling(self.favorite_files_table)
        fav_header = self.favorite_files_table.horizontalHeader()
        fav_header.setMinimumSectionSize(56)
        fav_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        fav_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        fav_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        fav_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        fav_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        self.favorite_files_table.setColumnWidth(1, 110)
        self.favorite_files_table.setColumnWidth(2, 82)
        self.favorite_files_table.setColumnWidth(3, 140)
        self.favorite_files_table.setColumnWidth(4, 280)
        self.favorite_files_table.doubleClicked.connect(self._open_favorite_file)
        files_layout.addWidget(self.favorite_files_table, 1)
        file_buttons = QHBoxLayout()
        file_buttons.setSpacing(7)
        self.open_favorite_button = QPushButton("打开收藏文件")
        self.open_favorite_button.clicked.connect(self._open_favorite_file)
        self.open_favorite_origin_button = QPushButton("打开原始位置")
        self.open_favorite_origin_button.clicked.connect(self._open_favorite_origin)
        self.remove_favorite_button = QPushButton("移除收藏")
        self.remove_favorite_button.setObjectName("DangerButton")
        self.remove_favorite_button.clicked.connect(self._remove_favorite_file)
        for button in (
            self.open_favorite_button,
            self.open_favorite_origin_button,
            self.remove_favorite_button,
        ):
            button.setMinimumHeight(32)
            file_buttons.addWidget(button)
        file_buttons.addStretch(1)
        files_layout.addLayout(file_buttons)

        self.favorites_splitter.addWidget(folders_panel)
        self.favorites_splitter.addWidget(files_panel)
        self.favorites_splitter.setStretchFactor(0, 0)
        self.favorites_splitter.setStretchFactor(1, 1)
        self.favorites_splitter.setSizes([240, 1000])
        layout.addWidget(self.favorites_splitter, 1)
        return page

    def _build_notice_bar(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        self.notice_bar = QFrame()
        self.notice_bar.setObjectName("NoticeBar")
        self.notice_bar.setVisible(False)
        notice_layout = QHBoxLayout(self.notice_bar)
        notice_layout.setContentsMargins(12, 6, 10, 6)
        notice_layout.setSpacing(8)
        self.notice_label = QLabel("")
        self.notice_label.setObjectName("NoticeText")
        self.notice_label.setWordWrap(False)
        notice_layout.addWidget(self.notice_label, 1)
        self.notice_view_button = QPushButton("查看")
        self.notice_view_button.setObjectName("NoticeButton")
        self.notice_view_button.clicked.connect(self._load_notice_record)
        notice_layout.addWidget(self.notice_view_button)
        self.notice_close_button = QToolButton()
        self.notice_close_button.setText("×")
        self.notice_close_button.setObjectName("NoticeClose")
        self.notice_close_button.clicked.connect(lambda: self.notice_bar.setVisible(False))
        notice_layout.addWidget(self.notice_close_button)
        row.addWidget(self.notice_bar, 1)
        return row

    def _build_footer(self) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.status_label = QLabel()
        self.status_label.setObjectName("StatusLabel")
        self.status_label.setWordWrap(False)
        self.status_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        footer.addWidget(self.status_label, 1)
        shortcut_hint = QLabel("Ctrl+F 关键字 · F5 搜索 · Esc 停止")
        shortcut_hint.setObjectName("HintLabel")
        footer.addWidget(shortcut_hint, 0, Qt.AlignmentFlag.AlignRight)
        return footer

    def _build_menu(self) -> None:
        file_menu = self.menuBar().addMenu("文件")
        open_data_action = QAction("打开数据目录", self)
        open_data_action.triggered.connect(self._open_data_directory)
        file_menu.addAction(open_data_action)
        export_action = QAction("导出数据库副本", self)
        export_action.triggered.connect(self.export_database_copy)
        file_menu.addAction(export_action)
        open_favorites_action = QAction("打开收藏夹目录", self)
        open_favorites_action.triggered.connect(self._open_favorites_root)
        file_menu.addAction(open_favorites_action)
        file_menu.addSeparator()
        exit_action = QAction("退出", self)
        exit_action.setShortcut(QKeySequence("Ctrl+Q"))
        exit_action.triggered.connect(self._quit_application)
        file_menu.addAction(exit_action)

        search_menu = self.menuBar().addMenu("搜索")
        start_action = QAction("开始搜索", self)
        start_action.setShortcut(QKeySequence("F5"))
        start_action.triggered.connect(self.start_search)
        search_menu.addAction(start_action)
        stop_action = QAction("停止搜索", self)
        stop_action.triggered.connect(self.stop_search)
        search_menu.addAction(stop_action)
        search_menu.addSeparator()
        focus_query_action = QAction("定位到关键字", self)
        focus_query_action.setShortcut(QKeySequence("Ctrl+F"))
        focus_query_action.triggered.connect(self._focus_query)
        search_menu.addAction(focus_query_action)
        focus_root_action = QAction("定位到搜索目录", self)
        focus_root_action.setShortcut(QKeySequence("Ctrl+L"))
        focus_root_action.triggered.connect(self._focus_root)
        search_menu.addAction(focus_root_action)

        help_menu = self.menuBar().addMenu("帮助")
        help_action = QAction("使用帮助与设置", self)
        help_action.triggered.connect(lambda: self.open_help(0))
        help_menu.addAction(help_action)
        about_action = QAction("关于文件搜索", self)
        about_action.triggered.connect(lambda: self.open_help(4))
        help_menu.addAction(about_action)

    def _install_shortcuts(self) -> None:
        bindings = (
            ("Ctrl+F", self._focus_query),
            ("Ctrl+L", self._focus_root),
            ("F5", self.start_search),
            ("Esc", self._handle_escape),
            ("Ctrl+1", lambda: self.tabs.setCurrentIndex(0)),
            ("Ctrl+2", lambda: self.tabs.setCurrentIndex(1)),
            ("Ctrl+3", lambda: self.tabs.setCurrentIndex(2)),
            ("Ctrl+4", lambda: self.tabs.setCurrentIndex(3)),
            ("Ctrl+5", lambda: self.tabs.setCurrentIndex(4)),
            ("Ctrl+6", lambda: self.tabs.setCurrentIndex(5)),
        )
        for sequence, callback in bindings:
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(callback)
            self._shortcuts.append(shortcut)

    def open_help(self, page: int = 0) -> None:
        if 0 <= page < self.help_dialog.nav.count():
            self.help_dialog.nav.setCurrentRow(page)
        self.help_dialog.refresh()
        self.help_dialog.show()
        self.help_dialog.raise_()
        self.help_dialog.activateWindow()

    # ---------------------------------------------------------------- tray ---
    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.tray_icon = None
            return
        tray = QSystemTrayIcon(build_app_icon(), self)
        tray.setToolTip(f"文件搜索 - 作者：{AUTHOR_NAME}")
        menu = QMenu(self)
        show_action = menu.addAction("显示主窗口")
        show_action.triggered.connect(self.show_and_raise)
        menu.addSeparator()
        self.tray_autostart_action = menu.addAction("开机自动启动")
        self.tray_autostart_action.setCheckable(True)
        self.tray_autostart_action.triggered.connect(self._on_tray_autostart_triggered)
        self.tray_close_action = menu.addAction("关闭时最小化到托盘")
        self.tray_close_action.setCheckable(True)
        self.tray_close_action.setChecked(self.close_to_tray_checkbox.isChecked())
        self.tray_close_action.triggered.connect(self._on_tray_close_triggered)
        menu.addSeparator()
        help_action = menu.addAction("帮助与设置")
        help_action.triggered.connect(lambda: self.open_help(0))
        quit_action = menu.addAction("退出")
        quit_action.triggered.connect(self._quit_application)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.messageClicked.connect(self.show_and_raise)
        tray.show()
        self.tray_icon = tray
        self._sync_autostart_state()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
    ):
            self.show_and_raise()

    def show_and_raise(self) -> None:
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def start_hidden(self) -> None:
        """Autostart entry point: stay in the tray and explain once."""

        if self.tray_icon is None:
            self.show()
            return
        self.hide()
        if not self._tray_notice_shown:
            self._tray_notice_shown = True
            self.tray_icon.showMessage(
                "文件搜索",
                "已在后台运行。单击或双击托盘图标即可打开。",
                QSystemTrayIcon.MessageIcon.Information,
                4000,
            )

    def _quit_application(self) -> None:
        self._really_quit = True
        for worker in (self.worker, self._task_worker):
            if worker is not None:
                worker.stop()
                if not worker.wait(15000):
                    self._really_quit = False
                    self._show_info(
                        "正在停止搜索",
                        "搜索线程仍在保存结果，请稍候再退出。",
                    )
                    return
        self.worker = None
        self._task_worker = None
        self._is_searching = False
        try:
            self.database.checkpoint()
        except Exception:
            pass
        if self.tray_icon is not None:
            self.tray_icon.hide()
        self.close()
        QApplication.quit()

    # ------------------------------------------------------------ settings ---
    def _setting_bool(self, key: str, default: bool) -> bool:
        value = self.settings.value(key, default)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    def _restore_settings(self) -> None:
        self._restoring_settings = True
        try:
            self._restore_settings_body()
        finally:
            self._restoring_settings = False

    def _restore_settings_body(self) -> None:
        root = self.settings.value("search/root", "", type=str) or ""
        if root and os.path.isdir(root):
            self.root_edit.setText(root)
        if not self.root_edit.text().strip():
            self.root_edit.setText(str(Path.home()))

        query = self.settings.value("search/query", "", type=str) or ""
        self.query_edit.setText(query)

        mode = self.settings.value("search/mode", "contains", type=str) or "contains"
        mode_index = self.mode_combo.findData(mode)
        if mode_index >= 0:
            self.mode_combo.setCurrentIndex(mode_index)

        self._syncing_toggles = True
        try:
            self.case_checkbox.setChecked(self._setting_bool("search/case_sensitive", False))
            self.hidden_checkbox.setChecked(self._setting_bool("search/include_hidden", False))
            target = self.settings.value("search/target", "", type=str) or ""
            if not target:
                target = "all" if self._setting_bool("search/include_folders", False) else "files"
            target_index = self.target_combo.findData(target)
            if target_index >= 0:
                self.target_combo.setCurrentIndex(target_index)
            self.folders_checkbox.setChecked(target != "files")
            self.merge_history_checkbox.setChecked(
                self._setting_bool("history/merge_same", False)
            )
            self.close_to_tray_checkbox.setChecked(
                self._setting_bool("window/close_to_tray", True)
            )
            self.hierarchy_checkbox.setChecked(
                self._setting_bool("results/hierarchy", False)
            )
        finally:
            self._syncing_toggles = False
        self.results_model.set_hierarchy(self.hierarchy_checkbox.isChecked())
        self._update_target_hint()

        if self.favorites is not None:
            self.favorites_root_edit.setText(str(self.favorites.root))
        else:
            self.favorites_root_edit.setText(
                self.settings.value("favorites/root", "", type=str) or ""
            )
            self.favorites_root_edit.setEnabled(False)
            self.favorites_apply_button.setEnabled(False)
            self.favorites_browse_button.setEnabled(False)

        geometry = self.settings.value("window/geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        if self._setting_bool("window/maximized", False):
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

        splitter_sizes = self.settings.value("window/favorites_splitter_sizes")
        if isinstance(splitter_sizes, list) and len(splitter_sizes) == 2:
            try:
                restored = [int(value) for value in splitter_sizes]
                if restored[0] > 100 and restored[1] > 100:
                    self.favorites_splitter.setSizes(restored)
            except (TypeError, ValueError):
                pass

        tab_index = self.settings.value("window/tab", 0)
        try:
            index = int(tab_index)
        except (TypeError, ValueError):
            index = 0
        if 0 <= index < self.tabs.count():
            self.tabs.setCurrentIndex(index)
        self._clamp_to_screen()

    def _clamp_to_screen(self) -> None:
        """Keep a restored geometry inside the current monitor."""

        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        max_width = max(760, available.width() - 24)
        max_height = max(440, available.height() - 24)
        width = min(self.width(), max_width)
        height = min(self.height(), max_height)
        if width != self.width() or height != self.height():
            self.resize(width, height)
        x = min(max(self.x(), available.left()), available.right() - width + 1)
        y = min(max(self.y(), available.top()), available.bottom() - height + 1)
        if x != self.x() or y != self.y():
            self.move(x, y)

    def _save_settings(self) -> None:
        if self._restoring_settings:
            return
        target = self.target_combo.currentData() or "files"
        self.settings.setValue("search/root", self.root_edit.text().strip())
        self.settings.setValue("search/query", self.query_edit.text().strip())
        self.settings.setValue("search/mode", self.mode_combo.currentData() or "contains")
        self.settings.setValue("search/target", target)
        self.settings.setValue("search/case_sensitive", self.case_checkbox.isChecked())
        self.settings.setValue("search/include_hidden", self.hidden_checkbox.isChecked())
        self.settings.setValue("search/include_folders", target != "files")
        self.settings.setValue("history/merge_same", self.merge_history_checkbox.isChecked())
        self.settings.setValue("window/close_to_tray", self.close_to_tray_checkbox.isChecked())
        self.settings.setValue("results/hierarchy", self.hierarchy_checkbox.isChecked())
        self.settings.setValue("window/geometry", self.saveGeometry())
        self.settings.setValue("window/maximized", self.isMaximized())
        self.settings.setValue("window/favorites_splitter_sizes", self.favorites_splitter.sizes())
        self.settings.setValue("window/tab", self.tabs.currentIndex())
        if self.favorites is not None:
            self.settings.setValue("favorites/root", str(self.favorites.root))
        self.settings.sync()

    # ----------------------------------------------------------- autostart ---
    def _sync_autostart_state(self) -> None:
        try:
            enabled = autostart.is_enabled()
            status = autostart.status_text()
        except autostart.AutostartError as exc:
            enabled = False
            status = str(exc)
        self._autostart_status = status
        self._syncing_toggles = True
        try:
            if hasattr(self, "autostart_checkbox"):
                self.autostart_checkbox.setChecked(enabled)
            if hasattr(self, "autostart_hint"):
                self.autostart_hint.setText(status)
            if self.menu_autostart_action is not None:
                self.menu_autostart_action.setChecked(enabled)
            if self.tray_autostart_action is not None:
                self.tray_autostart_action.setChecked(enabled)
        finally:
            self._syncing_toggles = False

    def _apply_autostart(self, enabled: bool) -> None:
        try:
            if enabled:
                autostart.enable()
            else:
                autostart.disable()
        except autostart.AutostartError as exc:
            self._sync_autostart_state()
            self._show_warning("开机自启动", str(exc))
            return
        self._sync_autostart_state()
        self.status_label.setText(
            "开机自启动已开启（仅当前用户，登录后隐藏到托盘）。"
            if enabled
            else "开机自启动已关闭。"
        )
        if getattr(self, "help_dialog", None) is not None:
            self.help_dialog.refresh()

    def _on_autostart_toggled(self, checked: bool) -> None:
        if self._syncing_toggles:
            return
        self._apply_autostart(checked)

    def _on_menu_autostart_triggered(self, checked: bool) -> None:
        if self._syncing_toggles:
            return
        self._apply_autostart(checked)

    def _on_tray_autostart_triggered(self, checked: bool) -> None:
        if self._syncing_toggles:
            return
        self._apply_autostart(checked)

    def _sync_tray_close_action(self, checked: bool) -> None:
        if self.tray_close_action is not None:
            self.tray_close_action.blockSignals(True)
            self.tray_close_action.setChecked(checked)
            self.tray_close_action.blockSignals(False)

    def _on_close_to_tray_toggled(self, checked: bool) -> None:
        if self._syncing_toggles:
            return
        self._sync_tray_close_action(checked)
        self._save_settings()

    def _on_menu_close_to_tray_triggered(self, checked: bool) -> None:
        if self._syncing_toggles:
            return
        self._syncing_toggles = True
        try:
            self.close_to_tray_checkbox.setChecked(checked)
        finally:
            self._syncing_toggles = False
        self._on_close_to_tray_toggled(checked)

    def _on_tray_close_triggered(self, checked: bool) -> None:
        if self._syncing_toggles:
            return
        self._syncing_toggles = True
        try:
            self.close_to_tray_checkbox.setChecked(checked)
        finally:
            self._syncing_toggles = False
        self._on_close_to_tray_toggled(checked)

    # ------------------------------------------------------------ searching ---
    def _on_target_changed(self, _index: int) -> None:
        if self._syncing_toggles:
            return
        target = self.target_combo.currentData() or "files"
        self._syncing_toggles = True
        try:
            self.folders_checkbox.setChecked(target != "files")
        finally:
            self._syncing_toggles = False
        self._update_target_hint()
        self._save_settings()

    def _on_folders_checkbox_toggled(self, checked: bool) -> None:
        if self._syncing_toggles:
            return
        target = self.target_combo.currentData() or "files"
        if checked and target == "files":
            index = self.target_combo.findData("all")
            if index >= 0:
                self.target_combo.setCurrentIndex(index)
        elif not checked and target != "files":
            index = self.target_combo.findData("files")
            if index >= 0:
                self.target_combo.setCurrentIndex(index)

    def _update_target_hint(self) -> None:
        target = self.target_combo.currentData() or "files"
        if target == "folders":
            self.query_edit.setPlaceholderText("输入文件夹名关键字；结果只显示文件夹")
            self.search_hint.setText(
                "当前只搜索文件夹：名称符合关键字的文件夹会作为结果，文件不会出现在结果中。"
            )
        elif target == "all":
            self.query_edit.setPlaceholderText("输入文件名或文件夹名关键字")
            self.search_hint.setText(
                "文件和文件夹都会参与匹配；文件夹结果显示为“文件夹”类型。"
            )
        else:
            self.query_edit.setPlaceholderText(
                "输入文件名关键字；通配符模式支持 * 和 ?，正则模式按名称匹配"
            )
            self.search_hint.setText(
                "当前目录内的同关键字历史会被合并对比；历史中有但本次未找到的文件会标为已删除。"
            )

    def _choose_directory(self) -> None:
        start = self.root_edit.text().strip() or str(Path.home())
        selected = QFileDialog.getExistingDirectory(self, "选择搜索目录", start)
        if selected:
            self.root_edit.setText(os.path.normpath(selected))
            self._save_settings()

    def _current_options(self) -> SearchOptions:
        target = self.target_combo.currentData() or "files"
        return SearchOptions(
            root=self.root_edit.text().strip(),
            term=self.query_edit.text().strip(),
            match_mode=self.mode_combo.currentData() or "contains",
            case_sensitive=self.case_checkbox.isChecked(),
            include_hidden=self.hidden_checkbox.isChecked(),
            include_folders=target != "files",
            folders_only=target == "folders",
        )

    def start_search(self) -> None:
        if self._is_searching or self.worker is not None:
            return
        if self._task_worker is not None:
            self.status_label.setText("定时任务正在后台运行，请稍候再开始手动搜索。")
            return

        root = normalize_root_path(self.root_edit.text())
        if not root or not os.path.isdir(root):
            self._show_warning(
                "无法开始搜索",
                "请选择一个存在且可访问的文件夹作为搜索目录。",
            )
            self.tabs.setCurrentIndex(0)
            self.root_edit.setFocus()
            return
        self.root_edit.setText(root)

        term = self.query_edit.text().strip()
        if not term:
            self._show_warning("无法开始搜索", "请输入文件名或文件夹名关键字。")
            self.tabs.setCurrentIndex(0)
            self.query_edit.setFocus()
            return

        options = self._current_options()
        try:
            QueryMatcher(options)
        except SearchError as exc:
            self._show_warning("无法开始搜索", str(exc))
            self.tabs.setCurrentIndex(0)
            self.query_edit.setFocus()
            return

        self._save_settings()
        self._viewing_record_id = None
        self._reset_filters()
        self.results_table.setSortingEnabled(False)
        self.results_model.clear()
        self.results_model.set_search_root(root)
        self._live_counts = self._empty_counts()
        self._update_counts()
        self._update_result_count()
        self._empty_message = "正在搜索，请稍候..."
        self._update_placeholder()
        self.tabs.setCurrentIndex(1)
        self.notice_bar.setVisible(False)

        self._is_searching = True
        self._terminal_received = False
        self.search_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.browse_button.setEnabled(False)
        self._set_search_inputs_enabled(False)
        self.progress_bar.setVisible(True)
        self.comparison_label.setText("正在读取历史记录并准备对比...")
        self.status_label.setText("正在准备搜索...")
        self._update_history_actions()

        worker = SearchWorker(
            options,
            self.database_path,
            self,
            merge_history=self.merge_history_checkbox.isChecked(),
        )
        worker.baseline_ready.connect(self._on_baseline_ready)
        worker.batch_ready.connect(self._on_batch)
        worker.progress_ready.connect(self._on_progress)
        worker.search_finished.connect(self._on_search_finished)
        worker.search_canceled.connect(self._on_search_canceled)
        worker.search_failed.connect(self._on_search_failed)
        worker.finished.connect(self._on_search_thread_finished)
        self.worker = worker
        worker.start()

    def stop_search(self) -> None:
        if self.worker is None or not self._is_searching:
            return
        self.stop_button.setEnabled(False)
        self.status_label.setText("正在停止搜索并保存已有结果，请稍候...")
        self.worker.stop()

    def _on_baseline_ready(self, bundle) -> None:
        if not self._is_searching:
            return
        if bundle.records:
            self.comparison_label.setText(self._describe_baseline_records(bundle.records))
        else:
            self.comparison_label.setText(
                "没有找到可对比的同关键字历史记录。本次结果将保存为首次记录，"
                "后续相同目录和关键字的搜索会显示文件变化。"
            )

    def _on_batch(self, rows) -> None:
        if not rows:
            return
        self.results_model.append_rows(rows)
        for row in rows:
            self._live_counts[row.status.value] += 1
            self._live_counts["total"] += 1
        self._update_counts()
        self._update_result_count()
        self._update_placeholder()

    def _on_progress(self, payload) -> None:
        stats = payload["stats"]
        parts = [
            f"正在搜索：已扫描 {stats.dirs_scanned:,} 个文件夹、{stats.files_scanned:,} 个文件",
            f"匹配 {stats.matched:,} 项",
            f"用时 {format_duration(stats.elapsed_ms)}",
        ]
        if stats.errors:
            parts.append(f"跳过 {stats.errors:,} 个无法访问的位置")
        self.status_label.setText("，".join(parts) + "。")

    def _on_search_finished(self, summary: SearchSummary) -> None:
        self._terminal_received = True
        self._finish_search_ui(summary, canceled=False)

    def _on_search_canceled(self, summary: SearchSummary) -> None:
        self._terminal_received = True
        self._finish_search_ui(summary, canceled=True)

    def _finish_search_ui(self, summary: SearchSummary, canceled: bool) -> None:
        self.progress_bar.setVisible(False)
        self.stop_button.setEnabled(False)
        self._set_search_inputs_enabled(True)
        self.browse_button.setEnabled(True)

        self.results_table.setSortingEnabled(True)
        self.results_table.sortByColumn(
            3 if self.hierarchy_checkbox.isChecked() else 0,
            Qt.SortOrder.AscendingOrder,
        )
        self._live_counts = {
            "first": summary.counts.get("first", 0),
            "new": summary.counts.get("new", 0),
            "deleted": summary.counts.get("deleted", 0),
            "modified": summary.counts.get("modified", 0),
            "unchanged": summary.counts.get("unchanged", 0),
            "total": summary.counts.get("total", 0),
        }
        self._update_counts()
        self._update_result_count()
        self._viewing_record_id = summary.record_id

        if canceled:
            self._empty_message = "搜索已取消，没有已保存的结果"
        else:
            self._empty_message = "没有找到匹配的文件" if not summary.options.folders_only else "没有找到匹配的文件夹"
        self._update_placeholder()

        if summary.baseline_records:
            baseline_text = self._describe_baseline_records(summary.baseline_records)
        else:
            baseline_text = (
                "本次为首次记录；后续相同目录和关键字的搜索会以它作为变更对比基线。"
            )
        if canceled:
            baseline_text = (
                "本次搜索已取消。已有结果已保存为历史记录，但取消的记录不参与后续变更对比。"
            )
        self.comparison_label.setText(baseline_text)

        stats = summary.stats
        if canceled:
            status = (
                f"搜索已取消，用时 {summary.duration_text}；"
                f"已扫描 {stats.dirs_scanned:,} 个文件夹、{stats.files_scanned:,} 个文件；"
                f"已保存 {summary.counts.get('total', 0):,} 条部分结果。"
            )
        else:
            status = (
                f"搜索完成，用时 {summary.duration_text}；"
                f"扫描 {stats.dirs_scanned:,} 个文件夹、{stats.files_scanned:,} 个文件；"
                f"结果 {summary.counts.get('total', 0):,} 条"
                f"（新增 {summary.counts.get('new', 0):,}，"
                f"已删除 {summary.counts.get('deleted', 0):,}，"
                f"已修改 {summary.counts.get('modified', 0):,}）。"
            )
        if summary.merged and not canceled:
            status += " 已按设置合并到同一目录与关键字的原记录。"
        if stats.errors:
            status += f" 跳过 {stats.errors:,} 个无法访问的位置。"
        if summary.save_error:
            status += " 历史记录保存失败。"
        self.status_label.setText(status)

        if summary.save_error:
            self._show_warning("历史记录保存失败", summary.save_error)

        self._refresh_history(select_id=summary.record_id, expand_selected=False)
        self._update_history_actions()

    def _on_search_failed(self, message: str) -> None:
        self._terminal_received = True
        self.progress_bar.setVisible(False)
        self.stop_button.setEnabled(False)
        self._set_search_inputs_enabled(True)
        self.browse_button.setEnabled(True)
        self._empty_message = "搜索未完成"
        self._update_placeholder()
        self.comparison_label.setText("搜索未完成，未生成可对比的历史记录。")
        self.status_label.setText("搜索未完成。")
        self._show_error("搜索失败", message)

    def _on_search_thread_finished(self) -> None:
        worker = self.worker
        self.worker = None
        self._is_searching = False
        self.search_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.browse_button.setEnabled(True)
        self._set_search_inputs_enabled(True)
        self.progress_bar.setVisible(False)
        if not self._terminal_received:
            self.status_label.setText("搜索已结束。")
        self._update_placeholder()
        self._update_history_actions()
        if worker is not None:
            worker.deleteLater()

    def _set_search_inputs_enabled(self, enabled: bool) -> None:
        for widget in (
            self.root_edit,
            self.query_edit,
            self.mode_combo,
            self.target_combo,
            self.case_checkbox,
            self.hidden_checkbox,
            self.folders_checkbox,
        ):
            widget.setEnabled(enabled)

    # ------------------------------------------------------- scheduled tasks ---
    def _setup_task_polling(self) -> None:
        self._task_poll_timer = QTimer(self)
        self._task_poll_timer.setTimerType(Qt.TimerType.CoarseTimer)
        self._task_poll_timer.setInterval(15_000)
        self._task_poll_timer.timeout.connect(self._check_due_tasks)
        self._task_poll_timer.start()

    @staticmethod
    def _task_due(task: ScheduledTaskRecord) -> bool:
        if not task.enabled:
            return False
        base = task.last_run_at or task.created_at
        try:
            moment = datetime.fromisoformat(base)
        except (TypeError, ValueError):
            return True
        if moment.tzinfo is None:
            moment = moment.astimezone()
        return datetime.now().astimezone() >= moment + timedelta(
            minutes=max(1, task.interval_minutes)
        )

    def _check_due_tasks(self) -> None:
        if self._task_worker is not None or self._is_searching or self.worker is not None:
            return
        try:
            tasks = self.database.list_scheduled_tasks()
        except Exception:
            return
        for task in tasks:
            if self._task_due(task):
                self._run_task(task)
                break

    def _refresh_scheduled_tasks(self, select_id: int | None = None) -> None:
        try:
            tasks = self.database.list_scheduled_tasks()
        except Exception as exc:
            self._show_error("读取定时任务失败", str(exc))
            return
        self._scheduled_tasks = {task.id: task for task in tasks}
        previous = select_id
        if previous is None and hasattr(self, "schedule_list"):
            current = self._selected_scheduled_task()
            previous = current.id if current is not None else None

        if not hasattr(self, "schedule_list"):
            return
        table = self.schedule_list
        table.blockSignals(True)
        table.setRowCount(0)
        for task in tasks:
            row = table.rowCount()
            table.insertRow(row)
            scope = (
                "文件夹"
                if task.folders_only
                else ("文件 + 文件夹" if task.include_folders else "文件")
            )
            task_item = QTableWidgetItem(f"{task.query} · {scope}")
            task_item.setData(Qt.ItemDataRole.UserRole, task.id)
            task_item.setToolTip(
                f"任务 #{task.id}\n"
                f"关键字：{task.query}\n搜索目录：{task.root}\n"
                f"搜索范围：{scope}\n关联历史记录："
                + (f"#{task.source_search_id}" if task.source_search_id else "无")
            )
            source_text = (
                f"#{task.source_search_id}" if task.source_search_id else "未关联"
            )
            source_item = QTableWidgetItem(source_text)
            source_item.setTextAlignment(
                Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
            )
            source_item.setToolTip(
                "这个任务只与这一条具体的历史记录对比；"
                "每次执行后会生成新快照并更新关联。"
            )
            directory_item = QTableWidgetItem(task.root)
            directory_item.setToolTip(task.root)
            interval_item = QTableWidgetItem(f"{task.interval_minutes} 分钟")
            interval_item.setTextAlignment(
                Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
            )
            last_item = QTableWidgetItem(
                display_datetime(task.last_run_at) if task.last_run_at else "尚未运行"
            )
            if task.enabled:
                status_text = task.last_status or "等待首次执行"
                color = "#15803D"
            else:
                status_text = "已停用" + (f" · {task.last_status}" if task.last_status else "")
                color = "#94A3B8"
            status_item = QTableWidgetItem(status_text)
            status_item.setForeground(QColor(color))
            for column, item in enumerate(
                (
                    task_item,
                    source_item,
                    directory_item,
                    interval_item,
                    last_item,
                    status_item,
                )
            ):
                table.setItem(row, column, item)
            if previous == task.id:
                table.selectRow(row)
        table.blockSignals(False)

        enabled_count = sum(1 for task in tasks if task.enabled)
        self.schedule_count_badge.setText(
            f"{len(tasks)} 个任务 · 启用 {enabled_count} 个"
        )
        self.schedule_stack.setCurrentWidget(
            self.schedule_list if tasks else self.schedule_empty_label
        )
        if tasks and self._selected_scheduled_task() is None and table.rowCount():
            table.selectRow(0)
        self._on_schedule_selection_changed()
        self._update_task_buttons()

    def _selected_scheduled_task(self) -> ScheduledTaskRecord | None:
        if not hasattr(self, "schedule_list"):
            return None
        row = self.schedule_list.currentRow()
        if row < 0:
            return None
        item = self.schedule_list.item(row, 0)
        if item is None:
            return None
        try:
            task_id = int(item.data(Qt.ItemDataRole.UserRole))
        except (TypeError, ValueError):
            return None
        return self._scheduled_tasks.get(task_id)

    def _on_schedule_selection_changed(self) -> None:
        task = self._selected_scheduled_task()
        if task is not None:
            self.schedule_interval_spin.blockSignals(True)
            self.schedule_interval_spin.setValue(task.interval_minutes)
            self.schedule_interval_spin.blockSignals(False)
        self._update_task_buttons()

    def _update_task_buttons(self) -> None:
        if not hasattr(self, "schedule_run_button"):
            return
        task = self._selected_scheduled_task()
        has_task = task is not None
        busy = self._task_worker is not None
        for button in (
            self.schedule_run_button,
            self.schedule_toggle_button,
            self.schedule_delete_button,
            self.schedule_apply_interval_button,
        ):
            button.setEnabled(has_task and not busy)
        self.schedule_history_button.setEnabled(
            not busy and self._selected_history_id() is not None
        )
        if task is not None:
            self.schedule_toggle_button.setText("停用" if task.enabled else "启用")
        else:
            self.schedule_toggle_button.setText("停用")

    def _on_schedule_interval_apply(self) -> None:
        task = self._selected_scheduled_task()
        if task is None:
            return
        try:
            self.database.set_scheduled_task_interval(
                task.id, self.schedule_interval_spin.value()
            )
        except Exception as exc:
            self._show_error("修改定时任务失败", str(exc))
            return
        self._refresh_scheduled_tasks(select_id=task.id)
        self.status_label.setText(
            f"定时任务「{task.query}」已改为每 {self.schedule_interval_spin.value()} 分钟执行。"
        )

    def _on_schedule_toggle(self) -> None:
        task = self._selected_scheduled_task()
        if task is None:
            return
        try:
            self.database.set_scheduled_task_enabled(task.id, not task.enabled)
        except Exception as exc:
            self._show_error("修改定时任务失败", str(exc))
            return
        self._refresh_scheduled_tasks(select_id=task.id)
        self.status_label.setText(
            "定时任务已启用。" if not task.enabled else "定时任务已停用。"
        )

    def _on_schedule_delete(self) -> None:
        task = self._selected_scheduled_task()
        if task is None:
            return
        text = (
            f"确定删除这个定时任务吗？\n\n"
            f"关键字：{_shorten(task.query, 50)}\n"
            f"目录：{_shorten_middle(task.root, 70)}\n"
            f"间隔：{task.interval_minutes} 分钟\n\n"
            "已经保存的搜索记录不会被删除。"
        )
        if not self._confirm("删除定时任务", text, "删除任务"):
            return
        try:
            self.database.delete_scheduled_task(task.id)
        except Exception as exc:
            self._show_error("删除定时任务失败", str(exc))
            return
        self._refresh_scheduled_tasks()
        self.status_label.setText("定时任务已删除。")

    def _on_schedule_add_history(self) -> None:
        group = self._selected_group()
        record = group.latest if group is not None else None
        if record is None:
            record_id = self._selected_history_id()
            if record_id is not None:
                record = self._history_records.get(record_id)
        if record is None:
            self._show_warning(
                "无法创建定时任务",
                "请先在“搜索记录”中选中一个搜索分组或一条运行记录。",
            )
            return
        options = SearchOptions(
            root=record.root,
            term=record.query,
            match_mode=record.match_mode,
            case_sensitive=record.case_sensitive,
            include_hidden=record.include_hidden,
            include_folders=record.include_folders,
            folders_only=record.folders_only,
        )
        try:
            task_id = self.database.create_scheduled_task(
                options,
                interval_minutes=30,
                source_search_id=record.id,
            )
        except Exception as exc:
            self._show_error("创建定时任务失败", str(exc))
            return
        self._refresh_scheduled_tasks(select_id=task_id)
        self.tabs.setCurrentIndex(4)
        self.status_label.setText(
            f"已为搜索记录 #{record.id} 创建定时任务，默认每 30 分钟执行。"
        )

    def _on_schedule_run_now(self) -> None:
        task = self._selected_scheduled_task()
        if task is not None:
            self._run_task(task)

    def _run_task(self, task: ScheduledTaskRecord) -> None:
        if self._task_worker is not None:
            return
        if self._is_searching or self.worker is not None:
            self.schedule_status_label.setText(
                "手动搜索正在进行，本次定时任务稍后再执行。"
            )
            return
        options = task.options()
        if not options.root or not os.path.isdir(options.root):
            self._mark_task_failure(task, f"搜索目录不存在：{options.root}")
            return
        if task.source_search_id is None:
            self._mark_task_failure(
                task, "任务未关联搜索历史，请在“搜索记录”中重新创建定时任务"
            )
            return
        try:
            if self.database.get_search(task.source_search_id) is None:
                self._mark_task_failure(
                    task,
                    f"关联的搜索记录 #{task.source_search_id} 已删除，请重新创建任务",
                )
                return
        except Exception:
            pass
        try:
            QueryMatcher(options)
        except SearchError as exc:
            self._mark_task_failure(task, str(exc))
            return

        self.schedule_status_label.setText(
            f"正在执行任务 #{task.id}「{task.query}」…"
        )
        worker = SearchWorker(
            options,
            self.database_path,
            self,
            merge_history=False,
            baseline_search_id=task.source_search_id,
            merge_search_id=task.source_search_id,
        )
        worker.search_finished.connect(self._on_task_finished)
        worker.search_canceled.connect(self._on_task_finished)
        worker.search_failed.connect(self._on_task_failed)
        worker.finished.connect(self._on_task_thread_finished)
        self._task_worker = worker
        self._task_running_id = task.id
        self._update_task_buttons()
        worker.start()

    def _on_task_finished(self, summary: SearchSummary) -> None:
        self._last_schedule_summary = summary
        task = (
            self._scheduled_tasks.get(self._task_running_id)
            if self._task_running_id is not None
            else None
        )
        changes = (
            summary.counts.get("new", 0)
            + summary.counts.get("deleted", 0)
            + summary.counts.get("modified", 0)
        )
        stamp = display_datetime(summary.finished_at)
        if summary.canceled:
            status_text = "已取消"
        elif changes:
            status_text = f"发现 {changes} 处变化"
        else:
            status_text = "无变化"
        if task is not None:
            try:
                self.database.mark_scheduled_task_run(
                    task.id,
                    run_at=summary.finished_at,
                    status=status_text,
                    change_count=changes,
                    record_id=summary.record_id,
                )
                self.database.add_scheduled_task_run(
                    task,
                    run_at=summary.finished_at,
                    status="已取消" if summary.canceled else "已完成",
                    change_count=changes,
                    new_count=summary.counts.get("new", 0),
                    deleted_count=summary.counts.get("deleted", 0),
                    modified_count=summary.counts.get("modified", 0),
                    result_count=summary.counts.get("total", 0),
                    record_id=summary.record_id,
                )
            except Exception:
                pass

        if summary.canceled:
            self.schedule_status_label.setText(f"{stamp} 任务已取消。")
        elif changes:
            text = (
                f"{stamp} 任务「{summary.options.term}」发现 {changes} 处变化："
                f"新增 {summary.counts.get('new', 0)}，"
                f"删除 {summary.counts.get('deleted', 0)}，"
                f"修改 {summary.counts.get('modified', 0)}。"
                f"共 {summary.counts.get('total', 0)} 条结果。"
            )
            self.schedule_status_label.setText(text)
            self.notice_label.setText(text)
            self.notice_bar.setVisible(True)
            self._notify_changes(summary, changes)
        else:
            self.schedule_status_label.setText(
                f"{stamp} 任务「{summary.options.term}」未发现变化"
                f"（共 {summary.counts.get('total', 0)} 条结果）。"
            )
        self._refresh_history(select_id=summary.record_id, expand_selected=False)
        self._refresh_scheduled_tasks(select_id=self._task_running_id)
        self._refresh_scheduled_task_runs()
        self._update_history_actions()

    def _mark_task_failure(self, task: ScheduledTaskRecord, message: str) -> None:
        self._last_schedule_error = message
        try:
            self.database.mark_scheduled_task_run(
                task.id,
                run_at=now_iso(),
                status=f"失败：{_shorten(message, 80)}",
                change_count=0,
                record_id=None,
            )
            self.database.add_scheduled_task_run(
                task,
                run_at=now_iso(),
                status=f"失败：{_shorten(message, 80)}",
                change_count=0,
                result_count=0,
                record_id=None,
            )
        except Exception:
            pass
        if "关联的搜索记录" in message or "未关联搜索历史" in message:
            try:
                self.database.set_scheduled_task_enabled(task.id, False)
            except Exception:
                pass
        self.schedule_status_label.setText(f"任务 #{task.id} 执行失败：{message}")
        self.status_label.setText("定时任务执行失败。")
        self._refresh_scheduled_tasks(select_id=task.id)
        self._refresh_scheduled_task_runs()

    def _on_task_failed(self, message: str) -> None:
        task = (
            self._scheduled_tasks.get(self._task_running_id)
            if self._task_running_id is not None
            else None
        )
        if task is not None:
            self._mark_task_failure(task, message)
        else:
            self.schedule_status_label.setText(f"定时任务失败：{message}")

    def _on_task_thread_finished(self) -> None:
        worker = self._task_worker
        self._task_worker = None
        self._task_running_id = None
        self._update_task_buttons()
        if worker is not None:
            worker.deleteLater()
        QTimer.singleShot(1500, self._check_due_tasks)

    def _notify_changes(self, summary: SearchSummary, changes: int) -> None:
        title = "文件搜索 · 定时任务发现变化"
        message = (
            f"任务：{_shorten(summary.options.term, 40)}\n"
            f"目录：{_shorten_middle(summary.options.root, 70)}\n"
            f"新增 {summary.counts.get('new', 0)}，"
            f"删除 {summary.counts.get('deleted', 0)}，"
            f"修改 {summary.counts.get('modified', 0)}"
            f"（共 {summary.counts.get('total', 0)} 条结果）"
        )
        if self.tray_icon is not None:
            self.tray_icon.showMessage(
                title,
                message,
                QSystemTrayIcon.MessageIcon.Information,
                9000,
            )
        QApplication.alert(self, 2500)
        self.status_label.setText(f"定时任务发现 {changes} 处变化。")

    def _load_notice_record(self) -> None:
        if self._last_schedule_summary is not None:
            record_id = self._last_schedule_summary.record_id
            if record_id is not None:
                self._load_history_record(record_id)
        self.notice_bar.setVisible(False)

    # -------------------------------------------------------------- history ---
    @staticmethod
    def _group_key(record: SearchRecordSummary) -> str:
        return "|".join(
            (
                path_key(record.root),
                record.query if record.case_sensitive else record.query.casefold(),
                record.match_mode,
                str(int(record.case_sensitive)),
                str(int(record.include_hidden)),
                str(int(record.include_folders)),
                str(int(record.folders_only)),
            )
        )

    def _build_groups(
        self, records: list[SearchRecordSummary]
    ) -> list[HistoryGroup]:
        groups: dict[str, HistoryGroup] = {}
        ordered: list[HistoryGroup] = []
        for record in records:
            key = self._group_key(record)
            group = groups.get(key)
            if group is None:
                group = HistoryGroup(
                    key=key,
                    root=record.root,
                    query=record.query,
                    match_mode=record.match_mode,
                    case_sensitive=record.case_sensitive,
                    include_hidden=record.include_hidden,
                    include_folders=record.include_folders,
                    folders_only=record.folders_only,
                )
                groups[key] = group
                ordered.append(group)
            group.records.append(record)
        return ordered

    def _refresh_history(
        self, select_id: int | None = None, *, expand_selected: bool = True
    ) -> None:
        previous_id = select_id if select_id is not None else self._selected_history_id()
        try:
            records = self.database.list_searches(limit=self._history_limit)
            total = self.database.count_searches()
        except Exception as exc:
            self._show_error("读取历史记录失败", str(exc))
            return

        self._history_records = {record.id: record for record in records}
        self._history_total = total
        self._history_groups = self._build_groups(records)
        self.history_count_badge.setText(
            f"{len(self._history_groups)} 组 / {total:,} 条"
            if total
            else "0 组"
        )
        self.load_more_history_button.setVisible(total > len(records))

        self.history_list.blockSignals(True)
        self.history_list.clear()
        target_item: QListWidgetItem | None = None
        target_group_key: str | None = None
        for group in self._history_groups:
            if previous_id is not None and any(
                record.id == previous_id for record in group.records
            ):
                target_group_key = group.key
                if expand_selected:
                    self._expanded_groups.add(group.key)
            item = self._make_group_item(group)
            self.history_list.addItem(item)
            if group.key in self._expanded_groups:
                for record in group.records:
                    child = self._make_run_item(record)
                    self.history_list.addItem(child)
                    if previous_id is not None and record.id == previous_id:
                        target_item = child
            if target_group_key == group.key and target_item is None:
                target_item = item
        if target_item is not None:
            self.history_list.setCurrentItem(target_item)
            self.history_list.scrollToItem(target_item)
        else:
            self.history_list.setCurrentRow(-1)
        self.history_list.blockSignals(False)

        if total == 0:
            self.history_stack.setCurrentWidget(self.history_empty_label)
        else:
            self.history_stack.setCurrentWidget(self.history_list)
        self._update_history_actions()

    def _make_group_item(self, group: HistoryGroup) -> QListWidgetItem:
        latest = group.latest
        arrow = "▾" if group.key in self._expanded_groups else "▸"
        label = "文件夹" if group.folders_only else ("文件夹 + 文件" if group.include_folders else "文件")
        metrics = self.history_list.fontMetrics()
        available = max(260, self.history_list.viewport().width() - 36)
        line1 = metrics.elidedText(
            f"{arrow}  {group.query}    {group.total_runs} 次 · {label}",
            Qt.TextElideMode.ElideRight,
            available,
        )
        line2 = metrics.elidedText(
            f"     {group.root}", Qt.TextElideMode.ElideMiddle, available
        )
        line3 = (
            f"     最近 {display_datetime(latest.started_at)}  |  "
            f"{latest.result_count} 条结果  |  "
            f"新增 {latest.new_count}  删除 {latest.deleted_count}  修改 {latest.modified_count}"
        )
        item = QListWidgetItem("\n".join((line1, line2, line3)))
        item.setData(Qt.ItemDataRole.UserRole, group.key)
        item.setData(Qt.ItemDataRole.UserRole + 1, "group")
        item.setData(Qt.ItemDataRole.UserRole + 2, group.latest_id)
        item.setSizeHint(QSize(0, metrics.lineSpacing() * 3 + 30))
        item.setToolTip(
            f"关键字：{group.query}\n"
            f"搜索目录：{group.root}\n"
            f"搜索范围：{label}\n"
            f"运行次数：{group.total_runs}\n"
            f"最近一次：{display_datetime(latest.started_at)}\n"
            "单击选中，双击展开/收起每次运行"
        )
        return item

    def _make_run_item(self, record: SearchRecordSummary) -> QListWidgetItem:
        state = "已取消" if record.canceled else "已保存"
        mode_label = MATCH_MODES.get(record.match_mode, record.match_mode)
        metrics = self.history_list.fontMetrics()
        available = max(260, self.history_list.viewport().width() - 54)
        text = (
            f"      ·  {display_datetime(record.started_at)}  |  "
            f"{record.result_count} 条  |  新增 {record.new_count}  "
            f"删除 {record.deleted_count}  修改 {record.modified_count}  |  "
            f"{mode_label}  |  {state}"
        )
        item = QListWidgetItem(
            metrics.elidedText(text, Qt.TextElideMode.ElideRight, available)
        )
        item.setData(Qt.ItemDataRole.UserRole, record.id)
        item.setData(Qt.ItemDataRole.UserRole + 1, "run")
        item.setData(Qt.ItemDataRole.UserRole + 2, record.id)
        item.setSizeHint(QSize(0, metrics.lineSpacing() + 20))
        if record.canceled:
            item.setForeground(QColor("#8A97A8"))
        item.setToolTip(
            f"关键字：{record.query}\n"
            f"搜索目录：{record.root}\n"
            f"匹配方式：{mode_label}\n"
            f"开始时间：{display_datetime(record.started_at)}\n"
            f"用时：{format_duration(record.duration_ms)}\n"
            f"结果：{record.result_count} 条\n"
            f"状态：{state}\n"
            f"合并次数：{record.run_count}"
        )
        return item

    def _selected_history_id(self) -> int | None:
        item = self.history_list.currentItem()
        if item is None:
            return None
        value = item.data(Qt.ItemDataRole.UserRole + 2)
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _selected_group(self) -> HistoryGroup | None:
        item = self.history_list.currentItem()
        if item is None:
            return None
        if item.data(Qt.ItemDataRole.UserRole + 1) != "group":
            return None
        key = item.data(Qt.ItemDataRole.UserRole)
        for group in self._history_groups:
            if group.key == key:
                return group
        return None

    def _load_more_history(self) -> None:
        if self._is_searching:
            return
        self._history_limit += 600
        self._refresh_history()

    def _update_history_actions(self) -> None:
        has_selection = self._selected_history_id() is not None
        can_use = has_selection and not self._is_searching
        self.view_history_button.setEnabled(can_use)
        self.delete_history_button.setEnabled(can_use)
        if hasattr(self, "schedule_selected_history_button"):
            self.schedule_selected_history_button.setEnabled(can_use)
        if hasattr(self, "schedule_history_button"):
            self.schedule_history_button.setEnabled(
                has_selection and not self._is_searching
            )
        can_clear = self._history_total > 0 and not self._is_searching
        self.clear_history_button.setEnabled(can_clear)
        if hasattr(self, "load_more_history_button"):
            self.load_more_history_button.setEnabled(not self._is_searching)
        if hasattr(self, "clear_history_action"):
            self.clear_history_action.setEnabled(can_clear)

    def _on_history_double_clicked(self, item: QListWidgetItem) -> None:
        kind = item.data(Qt.ItemDataRole.UserRole + 1)
        if kind == "group":
            key = item.data(Qt.ItemDataRole.UserRole)
            if key in self._expanded_groups:
                self._expanded_groups.discard(key)
            else:
                self._expanded_groups.add(key)
            self._refresh_history(select_id=None, expand_selected=False)
            for row in range(self.history_list.count()):
                candidate = self.history_list.item(row)
                if candidate.data(Qt.ItemDataRole.UserRole) == key:
                    self.history_list.setCurrentItem(candidate)
                    break
            return
        value = item.data(Qt.ItemDataRole.UserRole)
        try:
            record_id = int(value)
        except (TypeError, ValueError):
            return
        self._load_history_record(record_id)

    def _load_selected_history(self) -> None:
        record_id = self._selected_history_id()
        if record_id is None:
            return
        self._load_history_record(record_id)

    def _load_history_record(self, record_id: int) -> None:
        if self._is_searching:
            return
        try:
            data = self.database.get_search(record_id)
        except Exception as exc:
            self._show_error("读取历史记录失败", str(exc))
            return
        if data is None:
            self._show_warning("记录不存在", "这条搜索记录可能已经被删除。")
            self._refresh_history()
            return

        record, rows = data
        self._populate_form(record)
        self._reset_filters()
        self.results_model.set_search_root(record.root)
        self.results_table.setSortingEnabled(False)
        self.results_model.set_rows(rows)
        self.results_table.setSortingEnabled(True)
        self.results_table.sortByColumn(
            3 if self.hierarchy_checkbox.isChecked() else 0,
            Qt.SortOrder.AscendingOrder,
        )

        self._live_counts = {
            "first": record.first_count,
            "new": record.new_count,
            "deleted": record.deleted_count,
            "modified": record.modified_count,
            "unchanged": record.unchanged_count,
            "total": record.result_count,
        }
        self._viewing_record_id = record.id
        self._empty_message = "该历史记录没有结果"
        self._update_counts()
        self._update_result_count()
        self._update_placeholder()
        self.progress_bar.setVisible(False)
        self.tabs.setCurrentIndex(1)

        state = "已取消的部分记录" if record.canceled else "历史记录快照"
        self.status_label.setText(
            f"正在查看{state}：开始于 {display_datetime(record.started_at)}，"
            f"用时 {format_duration(record.duration_ms)}；"
            f"共保存 {record.result_count:,} 条结果。双击结果可打开文件。"
        )
        compared = len(record.compared_ids)
        if record.canceled:
            comparison = (
                "该记录是一次已取消的搜索，只保存了部分结果，因此不参与后续变更对比。"
            )
        elif compared:
            comparison = (
                f"该记录在保存时对比了 {compared} 条历史记录。"
                "当前显示的是当时的快照，不会重新扫描或修改记录。"
            )
        else:
            comparison = (
                "该记录是首次搜索快照，当时没有可对比的历史。"
                "当前显示的是当时的记录，不会重新扫描。"
            )
        if record.run_count > 1:
            comparison += f" 这条记录已合并 {record.run_count} 次搜索。"
        self.comparison_label.setText(comparison)
        self._select_history_item(record.id)
        self._update_history_actions()

    def _populate_form(self, record: SearchRecordSummary) -> None:
        self.root_edit.setText(record.root)
        self.query_edit.setText(record.query)
        mode_index = self.mode_combo.findData(record.match_mode)
        if mode_index >= 0:
            self.mode_combo.setCurrentIndex(mode_index)
        self.case_checkbox.setChecked(record.case_sensitive)
        self.hidden_checkbox.setChecked(record.include_hidden)
        target = "folders" if record.folders_only else ("all" if record.include_folders else "files")
        target_index = self.target_combo.findData(target)
        if target_index >= 0:
            self.target_combo.setCurrentIndex(target_index)
        self.folders_checkbox.setChecked(record.include_folders)
        self._update_target_hint()

    def _select_history_item(self, record_id: int) -> None:
        for group in self._history_groups:
            if not any(record.id == record_id for record in group.records):
                continue
            self._expanded_groups.add(group.key)
            self._refresh_history(select_id=record_id)
            return

    def _history_ids_for_selection(self) -> list[int]:
        group = self._selected_group()
        if group is not None:
            return [record.id for record in group.records]
        record_id = self._selected_history_id()
        return [record_id] if record_id is not None else []

    def _delete_selected_history(self) -> None:
        ids = self._history_ids_for_selection()
        if not ids or self._is_searching:
            return
        group = self._selected_group()
        if group is not None and group.count > 1:
            text = (
                f"确定删除这个搜索分组吗？\n\n"
                f"关键字：{_shorten(group.query, 60)}\n"
                f"目录：{_shorten_middle(group.root, 80)}\n"
                f"包含 {group.count} 次运行记录。\n\n"
                "删除后无法恢复，但不会删除磁盘上的文件。"
            )
            accept_text = "删除分组"
        else:
            record = self._history_records.get(ids[0])
            if record is None:
                self._refresh_history()
                return
            text = (
                f"确定删除这条搜索记录吗？\n\n"
                f"关键字：{_shorten(record.query, 60)}\n"
                f"目录：{_shorten_middle(record.root, 80)}\n\n"
                "删除后无法恢复，但不会删除磁盘上的文件。"
            )
            accept_text = "删除记录"
        if not self._confirm("删除搜索记录", text, accept_text):
            return
        try:
            self.database.delete_searches(ids)
        except Exception as exc:
            self._show_error("删除记录失败", str(exc))
            return
        if self._viewing_record_id in ids:
            self._clear_result_view("该历史记录已删除。")
        self._refresh_history()
        self.status_label.setText("搜索记录已删除。")

    def clear_history(self) -> None:
        if self._is_searching:
            return
        if self._history_total <= 0:
            return
        text = (
            f"确定清空全部 {self._history_total:,} 条搜索记录吗？\n\n"
            "这会删除所有结果快照和变更对比基线，但不会删除磁盘上的任何文件，"
            "也不会删除收藏夹中的文件。"
        )
        if not self._confirm("清空历史记录", text, "清空全部"):
            return
        try:
            removed = self.database.clear_all()
        except Exception as exc:
            self._show_error("清空历史记录失败", str(exc))
            return
        if self._viewing_record_id is not None:
            self._clear_result_view("历史记录已清空。")
        self._history_limit = 600
        self._expanded_groups.clear()
        self._refresh_history()
        self.status_label.setText(f"已清空 {removed:,} 条搜索记录。")

    def _clear_result_view(self, message: str) -> None:
        self.results_model.clear()
        self._live_counts = self._empty_counts()
        self._update_counts()
        self._update_result_count()
        self._viewing_record_id = None
        self._empty_message = "输入关键字并开始搜索"
        self._update_placeholder()
        self.comparison_label.setText("尚未进行搜索。完成搜索后，这里会显示对比信息。")
        self.status_label.setText(message)

    # --------------------------------------------------------------- filters ---
    def _schedule_result_filter(self) -> None:
        self._filter_timer.start()

    def _reset_filters(self) -> None:
        self._filter_timer.stop()
        self.result_filter_edit.blockSignals(True)
        self.folder_filter_edit.blockSignals(True)
        self.status_filter_combo.blockSignals(True)
        self.result_filter_edit.clear()
        self.folder_filter_edit.clear()
        self.status_filter_combo.setCurrentIndex(0)
        self.result_filter_edit.blockSignals(False)
        self.folder_filter_edit.blockSignals(False)
        self.status_filter_combo.blockSignals(False)
        self.results_model.set_filters("all", "", "")

    def _apply_result_filters(self) -> None:
        status = self.status_filter_combo.currentData() or "all"
        self.results_model.set_filters(
            status,
            self.result_filter_edit.text(),
            self.folder_filter_edit.text(),
        )
        self._update_result_count()
        self._update_placeholder()

    def _on_hierarchy_toggled(self, checked: bool) -> None:
        self.results_model.set_hierarchy(checked)
        self.settings.setValue("results/hierarchy", checked)
        if checked:
            self.results_table.sortByColumn(3, Qt.SortOrder.AscendingOrder)
        else:
            self.results_table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self._update_placeholder()

    def _update_result_count(self) -> None:
        total = self.results_model.total_rows
        visible = self.results_model.rowCount()
        if total > 0 and visible != total:
            self.result_count_badge.setText(f"显示 {visible:,} / {total:,} 条")
        else:
            self.result_count_badge.setText(f"共 {total:,} 条")

    def _update_placeholder(self) -> None:
        if self.results_model.total_rows == 0:
            text = self._empty_message
        elif self.results_model.rowCount() == 0:
            text = "没有符合筛选条件的结果"
        else:
            text = ""
        self.results_table.set_placeholder(text)

    def _update_counts(self) -> None:
        for key, _label, _color, _bg, _border in STAT_CARDS:
            value = self._live_counts.get(key, 0)
            self.stat_values[key].setText(f"{value:,}")

    # -------------------------------------------------------------- results ---
    def _selected_result_rows(self) -> list:
        selection = self.results_table.selectionModel()
        rows = []
        if selection is not None:
            seen: set[int] = set()
            for index in selection.selectedRows():
                if index.row() in seen:
                    continue
                seen.add(index.row())
                row = self.results_model.row_at(index.row())
                if row is not None:
                    rows.append(row)
        if not rows:
            index = self.results_table.currentIndex()
            if index.isValid():
                row = self.results_model.row_at(index.row())
                if row is not None:
                    rows.append(row)
        return rows

    def _show_result_context_menu(self, position) -> None:
        index = self.results_table.indexAt(position)
        if not index.isValid():
            return
        if not self.results_table.selectionModel().isRowSelected(index.row(), index.parent()):
            self.results_table.selectRow(index.row())
        row = self.results_model.row_at(index.row())
        if row is None:
            return

        menu = QMenu(self)
        open_action = menu.addAction("打开" + ("文件夹" if row.is_dir else "文件"))
        target_exists = os.path.isdir(row.path) if row.is_dir else os.path.isfile(row.path)
        open_action.setEnabled(target_exists)
        folder_action = menu.addAction("打开所在文件夹")
        folder = row.path if row.is_dir else (
            row.directory if os.path.isdir(row.directory) else os.path.dirname(row.path)
        )
        folder_action.setEnabled(os.path.isdir(folder))
        favorite_action = menu.addAction("收藏选中文件")
        favorite_action.setEnabled(
            any(not item.is_dir and os.path.isfile(item.path) for item in self._selected_result_rows())
        )
        menu.addSeparator()
        copy_path_action = menu.addAction("复制完整路径")
        copy_name_action = menu.addAction("复制名称")
        chosen = menu.exec(self.results_table.viewport().mapToGlobal(position))
        if chosen is copy_path_action:
            QApplication.clipboard().setText(row.path)
            self.status_label.setText("已复制完整路径。")
        elif chosen is copy_name_action:
            QApplication.clipboard().setText(row.name)
            self.status_label.setText("已复制名称。")
        elif chosen is open_action:
            self._open_path(row.path, "无法打开")
        elif chosen is folder_action:
            self._open_path(folder, "无法打开所在文件夹")
        elif chosen is favorite_action:
            self._favorite_selected_results()

    def _on_result_double_clicked(self, index) -> None:
        row = self.results_model.row_at(index.row())
        if row is None:
            return
        if row.is_dir:
            if not os.path.isdir(row.path):
                self._show_warning("文件夹不存在", f"该文件夹可能已被移动或删除。\n\n{row.path}")
                return
            self._open_path(row.path, "无法打开文件夹")
            return
        if not os.path.isfile(row.path):
            self._show_warning(
                "文件不存在",
                "该文件可能已被移动或删除，无法打开。\n\n" f"{row.path}",
            )
            return
        self._open_path(row.path, "无法打开文件")

    def _open_selected_result(self) -> None:
        rows = self._selected_result_rows()
        if not rows:
            return
        row = rows[0]
        if row.is_dir:
            self._open_path(row.path, "无法打开文件夹")
        elif not os.path.isfile(row.path):
            self._show_warning("文件不存在", f"该文件可能已被移动或删除。\n\n{row.path}")
        else:
            self._open_path(row.path, "无法打开文件")

    def _open_selected_result_folder(self) -> None:
        rows = self._selected_result_rows()
        if not rows:
            return
        row = rows[0]
        folder = row.path if row.is_dir else (
            row.directory if os.path.isdir(row.directory) else os.path.dirname(row.path)
        )
        self._open_path(folder, "无法打开所在文件夹")

    def _copy_selected_result_path(self) -> None:
        rows = self._selected_result_rows()
        if not rows:
            return
        QApplication.clipboard().setText(rows[0].path)
        self.status_label.setText("已复制完整路径。")

    # ------------------------------------------------------------- favorites ---
    def _refresh_favorites_folders(self, select_id: int | None = None) -> None:
        if self.favorites is None:
            self.favorite_count_badge.setText("不可用")
            self.favorite_files_title.setText("收藏夹不可用")
            return
        try:
            self.favorites.ensure_default_folder()
            folders = self.favorites.list_folders()
        except Exception as exc:
            self._show_error("读取收藏夹失败", str(exc))
            return

        previous = select_id if select_id is not None else self._selected_favorite_folder_id()
        self._favorite_folders = {folder.id: folder for folder in folders}
        self.favorite_count_badge.setText(
            f"{sum(folder.file_count for folder in folders)} 个文件 · {len(folders)} 个收藏夹"
        )

        self.favorites_folder_list.blockSignals(True)
        self.favorites_folder_list.clear()
        all_count = sum(folder.file_count for folder in folders)
        all_item = QListWidgetItem(f"全部收藏  ({all_count})")
        all_item.setData(Qt.ItemDataRole.UserRole, None)
        all_item.setToolTip("显示所有收藏夹中的文件")
        all_item.setSizeHint(QSize(0, 40))
        self.favorites_folder_list.addItem(all_item)
        target_item = all_item if previous is None else None
        for folder in folders:
            item = QListWidgetItem(f"{folder.name}  ({folder.file_count})")
            item.setData(Qt.ItemDataRole.UserRole, folder.id)
            item.setToolTip(str(self.favorites.folder_dir(folder)))
            item.setSizeHint(QSize(0, 40))
            self.favorites_folder_list.addItem(item)
            if previous == folder.id:
                target_item = item
        if target_item is not None:
            self.favorites_folder_list.setCurrentItem(target_item)
        else:
            self.favorites_folder_list.setCurrentRow(0)
        self.favorites_folder_list.blockSignals(False)
        self._refresh_favorite_files()

    def _selected_favorite_folder_id(self) -> int | None:
        item = self.favorites_folder_list.currentItem()
        if item is None:
            return None
        value = item.data(Qt.ItemDataRole.UserRole)
        if value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _current_favorite_folder(self) -> FavoriteFolderRecord | None:
        folder_id = self._selected_favorite_folder_id()
        if folder_id is None:
            return None
        return self._favorite_folders.get(folder_id)

    def _on_favorite_folder_selected(self) -> None:
        self._refresh_favorite_files()
        folder = self._current_favorite_folder()
        self.rename_favorite_folder_button.setEnabled(folder is not None)
        self.delete_favorite_folder_button.setEnabled(folder is not None)

    def _refresh_favorite_files(self) -> None:
        if self.favorites is None:
            return
        folder = self._current_favorite_folder()
        try:
            files = self.favorites.database.list_favorite_files(
                folder.id if folder is not None else None
            )
        except Exception as exc:
            self._show_error("读取收藏文件失败", str(exc))
            return
        self._favorite_files = {item.id: item for item in files}
        self.favorite_files_title.setText(
            "收藏的文件" if folder is None else f"收藏的文件 · {folder.name}"
        )
        table = self.favorite_files_table
        table.blockSignals(True)
        table.setRowCount(0)
        for fav in files:
            row = table.rowCount()
            table.insertRow(row)
            name_item = QTableWidgetItem(fav.filename)
            name_item.setData(Qt.ItemDataRole.UserRole, fav.id)
            name_item.setToolTip(str(self.favorites.file_path(fav)))
            folder_item = QTableWidgetItem(fav.folder_name)
            size_item = QTableWidgetItem(format_size(fav.size))
            size_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            added_item = QTableWidgetItem(display_datetime(fav.added_at))
            origin_item = QTableWidgetItem(fav.original_path)
            origin_item.setToolTip(fav.original_path)
            for column, item in enumerate(
                (name_item, folder_item, size_item, added_item, origin_item)
            ):
                table.setItem(row, column, item)
        table.blockSignals(False)
        self.rename_favorite_folder_button.setEnabled(folder is not None)
        self.delete_favorite_folder_button.setEnabled(folder is not None)

    def _selected_favorite_file(self) -> FavoriteFileRecord | None:
        table = self.favorite_files_table
        row = table.currentRow()
        if row < 0:
            return None
        item = table.item(row, 0)
        if item is None:
            return None
        try:
            file_id = int(item.data(Qt.ItemDataRole.UserRole))
        except (TypeError, ValueError):
            return None
        return self._favorite_files.get(file_id)

    def _create_favorite_folder(self) -> None:
        if self.favorites is None:
            return
        name, accepted = QInputDialog.getText(self, "新建收藏夹", "收藏夹名称：")
        if not accepted or not name.strip():
            return
        try:
            folder = self.favorites.create_folder(name)
        except Exception as exc:
            self._show_warning("新建收藏夹失败", str(exc))
            return
        self._refresh_favorites_folders(select_id=folder.id)
        self.status_label.setText(f"已创建收藏夹「{folder.name}」。")

    def _rename_favorite_folder(self) -> None:
        if self.favorites is None:
            return
        folder = self._current_favorite_folder()
        if folder is None:
            return
        name, accepted = QInputDialog.getText(
            self, "重命名收藏夹", "新的名称：", text=folder.name
        )
        if not accepted or not name.strip() or name.strip() == folder.name:
            return
        try:
            self.favorites.rename_folder(folder, name)
        except Exception as exc:
            self._show_warning("重命名收藏夹失败", str(exc))
            return
        self._refresh_favorites_folders(select_id=folder.id)
        self.status_label.setText("收藏夹名称与目录已更新，内部文件路径保持不变。")

    def _delete_favorite_folder(self) -> None:
        if self.favorites is None:
            return
        folder = self._current_favorite_folder()
        if folder is None:
            return
        text = (
            f"确定删除收藏夹「{folder.name}」吗？\n\n"
            f"其中 {folder.file_count} 个收藏文件副本会一并删除，原始文件不受影响。"
        )
        if not self._confirm("删除收藏夹", text, "删除收藏夹"):
            return
        try:
            self.favorites.delete_folder(folder)
        except Exception as exc:
            self._show_error("删除收藏夹失败", str(exc))
            return
        self._refresh_favorites_folders()
        self.status_label.setText("收藏夹已删除，原始文件未受影响。")

    def _remove_favorite_file(self) -> None:
        if self.favorites is None:
            return
        favorite = self._selected_favorite_file()
        if favorite is None:
            return
        if not self._confirm(
            "移除收藏",
            f"确定从收藏夹移除「{favorite.filename}」的副本吗？\n\n原始文件不会受影响。",
            "移除收藏",
        ):
            return
        try:
            self.favorites.remove_file(favorite)
        except Exception as exc:
            self._show_error("移除收藏失败", str(exc))
            return
        self._refresh_favorites_folders()
        self.status_label.setText("已移除收藏文件副本。")

    def _open_favorite_file(self) -> None:
        if self.favorites is None:
            return
        favorite = self._selected_favorite_file()
        if favorite is None:
            return
        self._open_path(str(self.favorites.file_path(favorite)), "无法打开收藏文件")

    def _open_favorite_origin(self) -> None:
        favorite = self._selected_favorite_file()
        if favorite is None:
            return
        origin = favorite.original_path
        folder = origin if os.path.isdir(origin) else os.path.dirname(origin)
        self._open_path(folder, "无法打开原始位置")

    def _browse_favorites_root(self) -> None:
        start = self.favorites_root_edit.text().strip() or str(Path.home())
        selected = QFileDialog.getExistingDirectory(self, "选择收藏夹根目录", start)
        if selected:
            self.favorites_root_edit.setText(os.path.normpath(selected))

    def _apply_favorites_root(self) -> None:
        if self.favorites is None:
            return
        raw = self.favorites_root_edit.text().strip().strip('"')
        if not raw:
            self._show_warning("收藏夹路径", "请选择一个收藏夹根目录。")
            return
        new_root = os.path.normpath(
            os.path.abspath(os.path.expandvars(os.path.expanduser(raw)))
        )
        old_root = str(self.favorites.root)
        if os.path.normcase(new_root) == os.path.normcase(old_root):
            self.settings.setValue("favorites/root", old_root)
            self.settings.sync()
            self.favorites_root_edit.setText(old_root)
            self.status_label.setText("收藏夹根目录未变化。")
            return
        total = self.favorites.total_files()
        if total > 0:
            text = (
                f"确定把收藏夹根目录改为下面的位置吗？\n\n{new_root}\n\n"
                f"现有 {total} 个收藏文件副本会全部移动到新目录，原始文件不受影响。"
            )
            if not self._confirm("修改收藏夹路径", text, "移动并应用"):
                return
        try:
            self.favorites.change_root(new_root)
        except Exception as exc:
            self._show_error("修改收藏夹路径失败", str(exc))
            self.favorites_root_edit.setText(str(self.favorites.root))
            return
        self.settings.setValue("favorites/root", str(self.favorites.root))
        self.settings.sync()
        self.favorites_root_edit.setText(str(self.favorites.root))
        self._refresh_favorites_folders()
        self.status_label.setText(
            f"收藏夹根目录已更新，已有收藏文件已迁移到：{self.favorites.root}"
        )

    def _open_favorites_root(self) -> None:
        if self.favorites is None:
            if self._favorites_error:
                self._show_warning("收藏夹不可用", self._favorites_error)
            return
        self._open_path(str(self.favorites.open_directory()), "无法打开收藏夹目录")

    def _favorite_selected_results(self) -> None:
        if self.favorites is None:
            self._show_warning("收藏夹不可用", self._favorites_error or "收藏夹目录无法访问。")
            return
        rows = self._selected_result_rows()
        paths = [
            row.path
            for row in rows
            if not row.is_dir and os.path.isfile(row.path)
        ]
        if not paths:
            self._show_warning(
                "无法收藏",
                "请先在“搜索结果”中选中一个或多个存在的文件。"
                "文件夹和已删除的文件不能收藏。",
            )
            return
        folders = self.favorites.list_folders()
        names = [folder.name for folder in folders]
        default_name = names[0] if names else "默认收藏"
        dialog = FavoriteFolderDialog(self, names, default_name)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        chosen = dialog.chosen_name()
        try:
            folder = next(
                (item for item in folders if item.name.casefold() == chosen.casefold()),
                None,
            )
            if folder is None:
                folder = self.favorites.create_folder(sanitize_folder_name(chosen))
            added, skipped, errors = self.favorites.add_files(folder, paths)
        except Exception as exc:
            self._show_error("收藏失败", str(exc))
            return

        self._refresh_favorites_folders(select_id=folder.id)
        self.tabs.setCurrentIndex(3)
        parts = [f"已收藏 {len(added)} 个文件到「{folder.name}」"]
        if skipped:
            parts.append(f"跳过 {len(skipped)} 个已收藏文件")
        if errors:
            parts.append(f"{len(errors)} 个失败")
        self.status_label.setText("；".join(parts) + "。")
        if errors:
            self._show_warning("部分文件未能收藏", "\n".join(errors[:12]))

    # --------------------------------------------------------------- helpers ---
    def _describe_baseline_records(self, records) -> str:
        if not records:
            return "没有可对比的历史记录。"
        latest = max(record.started_at for record in records)
        return (
            f"变更对比：已合并 {len(records)} 条可对比的历史记录"
            f"（最近一次 {display_datetime(latest)}）。"
            "这些记录的关键字和匹配选项相同，且其搜索目录位于当前目录内；"
            "历史中有但本次未找到的文件标为已删除。"
        )

    def _focus_query(self) -> None:
        self.tabs.setCurrentIndex(0)
        self.query_edit.setFocus()
        self.query_edit.selectAll()

    def _focus_root(self) -> None:
        self.tabs.setCurrentIndex(0)
        self.root_edit.setFocus()
        self.root_edit.selectAll()

    def _handle_escape(self) -> None:
        if self._is_searching:
            self.stop_search()
        else:
            self.result_filter_edit.clear()
            self.folder_filter_edit.clear()

    def _on_tab_changed(self, index: int) -> None:
        if index == 3:
            self._refresh_favorites_folders()
        elif index == 4:
            self._refresh_scheduled_tasks()
        elif index == 5:
            self._refresh_scheduled_task_runs()
        self.settings.setValue("window/tab", index)

    def _open_data_directory(self) -> None:
        self._open_path(str(self.database_path.parent), "无法打开数据目录")

    def export_database_copy(self) -> None:
        """Write a consistent snapshot the user can open in any DB viewer."""

        default_name = str(
            Path.home() / "Desktop" / f"FileSearcher-history-{__version__}.db"
        )
        selected, _filter = QFileDialog.getSaveFileName(
            self,
            "导出数据库副本",
            default_name,
            "SQLite 数据库 (*.db);;所有文件 (*)",
        )
        if not selected:
            return
        try:
            target = self.database.backup_to(selected)
        except (sqlite3.Error, OSError) as exc:
            self._show_error("导出数据库失败", str(exc))
            return
        self.status_label.setText(f"数据库副本已导出：{target}")
        self._show_info(
            "导出完成",
            f"已导出一份一致的数据库副本：\n{target}\n\n"
            "可以直接用任意 SQLite 查看工具打开，不会影响正在运行的程序。",
        )

    def _open_path(self, path: str, error_title: str) -> None:
        if not path or not os.path.exists(path):
            self._show_warning(error_title, f"路径不存在：\n{path}")
            return
        try:
            if hasattr(os, "startfile"):
                os.startfile(path)  # type: ignore[attr-defined]
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        except Exception as exc:
            self._show_warning(error_title, f"{exc}\n\n{path}")

    def _confirm(self, title: str, text: str, accept_text: str) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(text)
        accept = box.addButton(accept_text, QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is accept

    def _show_info(self, title: str, text: str) -> None:
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(text)
        box.addButton("知道了", QMessageBox.ButtonRole.AcceptRole)
        box.exec()

    def _show_warning(self, title: str, text: str) -> None:
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(text)
        box.addButton("知道了", QMessageBox.ButtonRole.AcceptRole)
        box.exec()

    def _show_error(self, title: str, text: str) -> None:
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Icon.Critical)
        box.setText(text)
        box.addButton("知道了", QMessageBox.ButtonRole.AcceptRole)
        box.exec()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._clamp_to_screen()
        if not self._did_initial_show_refresh:
            self._did_initial_show_refresh = True
            QTimer.singleShot(0, self._refresh_history)

    # ---------------------------------------------------------------- close ---
    def closeEvent(self, event) -> None:
        self._save_settings()
        for worker in (self.worker, self._task_worker):
            if worker is not None:
                worker.stop()
                if not worker.wait(15000):
                    self._show_info(
                        "正在停止搜索",
                        "搜索线程仍在保存结果，请稍候再关闭窗口。",
                    )
                    event.ignore()
                    return
        self.worker = None
        self._task_worker = None
        self._is_searching = False

        close_to_tray = (
            self.close_to_tray_checkbox.isChecked()
            and self.tray_icon is not None
            and not self._really_quit
        )
        if close_to_tray:
            event.ignore()
            self.hide()
            if not self._tray_notice_shown:
                self._tray_notice_shown = True
                self.tray_icon.showMessage(
                    "文件搜索",
                    "程序已最小化到托盘。双击托盘图标可重新打开，右键可退出。",
                    QSystemTrayIcon.MessageIcon.Information,
                    4000,
                )
            return
        try:
            self.database.checkpoint()
        except Exception:
            pass
        super().closeEvent(event)
        if self.tray_icon is not None and not self._really_quit:
            self.tray_icon.hide()
            QApplication.quit()
