"""Main PyQt6 window for the local file searcher.

The interface is intentionally compact: a slim header, movable tabs and a status
line.  Long pages scroll vertically, result/history/favorite/copy lists support
kinetic finger scrolling, and behaviour switches live in the Help dialog so the
search page stays focused on searching.

The public attributes used by the test-suite (``root_edit``, ``query_edit``,
``results_model``, ``history_list`` ...) are kept stable.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from PyQt6 import sip

from PyQt6.QtCore import (
    QDateTime,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QTime,
    QTimer,
    QUrl,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QCursor,
    QDesktopServices,
    QDoubleValidator,
    QIcon,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
    QValidator,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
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
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QScrollBar,
    QScroller,
    QScrollerProperties,
    QSizePolicy,
    QStyle,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QSystemTrayIcon,
    QTabBar,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTimeEdit,
    QToolButton,
    QToolTip,
    QTreeWidget,
    QTreeWidgetItem,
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
    display_query,
    format_duration,
    format_minutes,
    format_size,
    normalize_query,
    normalize_root_path,
    now_iso,
    parse_minutes,
    path_key,
    quiet_time,
)
from .copier import (
    COPY_MODE_HINTS,
    COPY_MODE_LABELS,
    CopyError,
    CopyFileResult,
    CopyOptions,
    CopyPlan,
    CopySummary,
    format_copy_status,
    parse_filter_text,
    validate_copy_options,
)
from .copy_worker import CopyWorker, FavoriteCopyWorker
from .database import (
    SOURCE_MANUAL,
    SOURCE_SCHEDULE,
    CopyRunRecord,
    CopyTaskRecord,
    FavoriteFileRecord,
    FavoriteFolderRecord,
    HistoryDatabase,
    HistoryTemplateRecord,
    QuietPeriodRecord,
    ScheduledTaskRecord,
    ScheduledTaskRunRecord,
    SearchRecordSummary,
    copy_template_fingerprint,
    default_database_path,
    default_favorites_directory,
    is_writable_directory,
    search_template_fingerprint,
)
from .favorites import (
    FavoritesError,
    FavoritesManager,
    sanitize_folder_name,
)
from .results_model import ResultsTable, ResultsTableModel
from .worker import SearchSummary, SearchWorker, display_task_name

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
GITHUB_URL = "https://github.com/moshushiwwq/FileSearcher"
GITHUB_DISPLAY = "github.com/moshushiwwq/FileSearcher"
GITHUB_ISSUES_URL = "https://github.com/moshushiwwq/FileSearcher/issues"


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


def grab_drag_scrolling(view: QAbstractItemView) -> None:
    """Allow vertical scrolling by dragging with the left mouse button."""

    if QApplication.platformName().lower() in {"offscreen", "minimal"}:
        return
    target = view.viewport()
    if target is None:
        return
    try:
        QScroller.ungrabGesture(target)
        QScroller.grabGesture(
            target, QScroller.ScrollerGestureType.LeftMouseButtonGesture
        )
    except (AttributeError, RuntimeError):
        pass


# 所有列表 / 表格统一的最小高度：大约 8 行。
LIST_MIN_HEIGHT = 400
LIST_ROW_HEIGHT = 32
# 列表里的文件名列至少留出这么宽，宁可横向滚动也不省略文件名。
LIST_NAME_COLUMN_MIN = 220


def mark_name_column(view: QAbstractItemView, column: int) -> None:
    """把某一列登记为“名称列”。

    名称列按内容自动撑宽、不省略文字（详见 ``fit_name_columns``）。
    """

    columns = getattr(view, "_name_columns", None)
    if columns is None:
        columns = set()
        view._name_columns = columns
    columns.add(int(column))


def _name_columns_of(view: QAbstractItemView) -> list[int]:
    return sorted(getattr(view, "_name_columns", set()))


def name_column_width(view: QAbstractItemView, column: int) -> int:
    """名称列需要的宽度：表头与最长内容取大，并对中文做宽字修正。

    只看可见行是不够的（大结果集里远端行的名称会更长），所以对表格模型
    会按全量数据算一次；行数极多时只扫描前 4000 行，避免拖慢界面。
    """

    header = getattr(view, "horizontalHeader", lambda: None)()
    if header is None:
        return LIST_NAME_COLUMN_MIN
    metrics = header.fontMetrics()
    text = str(header.model().headerData(column, Qt.Orientation.Horizontal) or "")
    longest = metrics.horizontalAdvance(text)

    model = getattr(view, "model", lambda: None)()
    if model is not None and hasattr(model, "rowCount"):
        rows = min(model.rowCount(), 4000)
        for row in range(rows):
            cell = str(model.index(row, column).data() or "")
            longest = max(longest, metrics.horizontalAdvance(cell))

    # 分组树 / 列表：取所有条目里最长的一行。
    if isinstance(view, QTreeWidget):
        stack = [
            view.topLevelItem(index) for index in range(view.topLevelItemCount())
        ]
        while stack:
            item = stack.pop()
            longest = max(
                longest,
                metrics.horizontalAdvance(item.text(column)) + 12 * item.level(),
            )
            stack.extend(item.child(index) for index in range(item.childCount()))
    if isinstance(view, QListWidget):
        for row in range(view.count()):
            item = view.item(row)
            if item is not None:
                longest = max(longest, metrics.horizontalAdvance(item.text()))

    # 字号 / 字体在构造时可能还没生效（样式表稍后才应用）：此时用的是系统
    # 默认字体（13px 界面字体行高会更大），量出来的宽度会偏小。这种情况下按
    # 中文宽字大约 1.7 倍放宽；字体已生效时只留内边距余量，避免留大片空白。
    polished = header.fontMetrics().height() >= 13
    scaled = longest + 34 if polished else int(longest * 1.7) + 32
    return max(LIST_NAME_COLUMN_MIN, scaled)


def fit_name_columns(view: QAbstractItemView) -> None:
    """让名称列自动变宽、且不省略文字。内容变化后需要重新调用。"""

    columns = _name_columns_of(view)
    if not columns:
        return
    header = getattr(view, "horizontalHeader", lambda: None)()
    if header is None:
        return
    # 字号来自样式表，控件构造时可能还没应用；先按当前样式解析一次字体，
    # 否则量出来的宽度会偏小、名称被截断。
    header.ensurePolished()
    view.ensurePolished()
    for column in columns:
        width = name_column_width(view, column)
        # 固定列 / 拉伸列设 setColumnWidth 不生效，先切到可交互宽度。
        if header.sectionResizeMode(column) in (
            QHeaderView.ResizeMode.Fixed,
            QHeaderView.ResizeMode.Stretch,
        ):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
        if view.columnWidth(column) != width:
            view.setColumnWidth(column, width)
    view.setTextElideMode(Qt.TextElideMode.ElideNone)


def configure_table_list(view: QAbstractItemView, *, name_columns=()) -> None:
    """所有表格的统一设置：至少 400px 高、只能上下滚、名称完整显示。"""

    _make_vertical_only(view)
    view.setMinimumHeight(LIST_MIN_HEIGHT)
    view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    # 只允许上下滑动：左右方向不响应滚轮 / 拖动；需要时用横向滚动条。
    view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    view.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    view.setTextElideMode(Qt.TextElideMode.ElideNone)
    for column in name_columns:
        mark_name_column(view, column)
    # 不省略文字，名称列宽度由 fit_name_columns 按内容算。
    fit_name_columns(view)


def configure_list_widget(view: QAbstractItemView) -> None:
    """QListWidget / QTreeWidget 版本：至少 400px 高、只允许上下滑动。"""

    _make_vertical_only(view)
    view.setMinimumHeight(LIST_MIN_HEIGHT)
    view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    view.setTextElideMode(Qt.TextElideMode.ElideNone)
    # 名称过长时换行显示，而不是截断成“...”。
    view.setWordWrap(True)
    fit_name_columns(view)


def _make_vertical_only(view: QAbstractItemView) -> None:
    """把列表/表格的实现类换成“只上下滑动”的版本（保留原对象与信号）。"""

    if isinstance(view, VerticalOnlyListViewMixin):
        return
    for kind, replacement in (
        (QTableWidget, ListTableWidget),
        (QTreeWidget, ListTreeWidget),
        (QListWidget, ListWidgetVertical),
    ):
        if type(view) is kind:
            view.__class__ = replacement
            return


class VerticalOnlyListViewMixin:
    """滚轮 / 触摸拖动只做上下滑动，绝不左右移动列表内容。"""

    def wheelEvent(self, event) -> None:  # noqa: N802 (Qt API name)
        delta = event.angleDelta()
        if delta.x() and abs(delta.x()) > abs(delta.y()):
            # 横向滚轮（触控板左右滑）：列表内容不左右移动，直接忽略。
            event.accept()
            return
        super().wheelEvent(event)


class ResultsView(ResultsTable, VerticalOnlyListViewMixin):
    """搜索结果表：只做纵向滚动，名称完整显示。"""

    def sizeHintForColumn(self, column: int) -> int:  # noqa: N802 (Qt API name)
        return super().sizeHintForColumn(column)


class ListTableWidget(VerticalOnlyListViewMixin, QTableWidget):
    """记录 / 任务 / 收藏等表格：只上下滑动，名称列完整显示。"""


class ListTreeWidget(VerticalOnlyListViewMixin, QTreeWidget):
    """分组树：只上下滑动，不左右移动。"""


class ListWidgetVertical(VerticalOnlyListViewMixin, QListWidget):
    """普通列表：只上下滑动，不左右移动。"""


def fit_name_columns_after_model_change(view: QAbstractItemView) -> None:
    """模型数据变化后重新撑开名称列（结果追加、筛选、排序后调用）。"""

    fit_name_columns(view)

class PageSpinBox(QSpinBox):
    """QSpinBox whose wheel never hijacks a page scroll by accident.

    Digits used to be plain ``QLineEdit``.  They are ``QSpinBox`` now so arrows,
    keyboard and wheel all work, but without this guard a touchpad page scroll
    that happens to end over the field would change the number.  With focus the
    wheel edits the value; without focus the event is ignored so the enclosing
    ``QScrollArea`` (or the list view) keeps scrolling.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setButtonSymbols(QSpinBox.ButtonSymbols.UpDownArrows)
        self.setAccelerated(True)
        self.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt API name
        if self.hasFocus():
            self.stepBy(1 if event.angleDelta().y() > 0 else -1)
            event.accept()
            return
        event.ignore()


class PageDateTimeEdit(QDateTimeEdit):
    """QDateTimeEdit with the same wheel rule as ``PageSpinBox``."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setButtonSymbols(
            QAbstractSpinBox.ButtonSymbols.UpDownArrows
        )
        self.setAccelerated(True)

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt API name
        if self.hasFocus():
            super().wheelEvent(event)
            return
        event.ignore()


class PageTimeEdit(QTimeEdit):
    """QTimeEdit with the same wheel rule as ``PageSpinBox``."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setButtonSymbols(
            QAbstractSpinBox.ButtonSymbols.UpDownArrows
        )

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt API name
        if self.hasFocus():
            super().wheelEvent(event)
            return
        event.ignore()


class HistoryTree(QTreeWidget):
    """搜索记录左栏的分组树；保留旧 ``QListWidget`` 的 ``count``/``setCurrentRow`` 语义。"""

    def count(self) -> int:  # noqa: D401 - compatibility helper
        return self.topLevelItemCount()

    def setCurrentRow(self, row: int) -> None:  # noqa: N802 - old Qt naming
        if row < 0:
            self.setCurrentItem(None)
        elif row < self.topLevelItemCount():
            self.setCurrentItem(self.topLevelItem(row))

    def currentRow(self) -> int:  # noqa: N802 - old Qt naming
        item = self.currentItem()
        return self.indexOfTopLevelItem(item) if item is not None else -1

    def item(self, row: int) -> QTreeWidgetItem | None:  # noqa: A003 - old API
        if 0 <= row < self.topLevelItemCount():
            return self.topLevelItem(row)
        return None


class PageSizeSpin(QAbstractSpinBox):
    """可滚动的大小输入框：数字 + KB/MB/GB 单位。

    ``QDoubleSpinBox`` 无法直接带单位后缀，这里用紧凑的 ``QAbstractSpinBox``
    实现：方向键 / 上下按钮按 ``step`` 增减，滚轮规则与 ``PageSpinBox`` 一致
    （有焦点才改数值，否则让外层滚动区域继续滚动）。
    """

    UNITS = (("KB", 1024), ("MB", 1024 ** 2), ("GB", 1024 ** 3))

    valueChanged = pyqtSignal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("FilterSpin")
        self.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.UpDownArrows)
        self.setAccelerated(True)
        self.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.setKeyboardTracking(False)
        self._decimals = 2
        self._maximum = 1024.0 * 1024 * 1024 * 1024
        self._step = 1.0
        self._unit_index = 1  # MB
        self._value = 0.0
        self._text = "0"
        self.setRange(0.0, 1024.0 * 1024 * 1024)

    # ---- 数值 / 单位 ---------------------------------------------------------
    def bytes_value(self) -> int:
        return int(round(self._value * self.UNITS[self._unit_index][1]))

    def set_bytes(self, value: int, *, auto_unit: bool = True) -> None:
        total = max(0, int(value))
        unit_index = self._unit_index
        if auto_unit and total:
            for index, (_label, scale) in enumerate(self.UNITS):
                if total < scale * 1024 or index == len(self.UNITS) - 1:
                    unit_index = index
                    break
        scale = self.UNITS[unit_index][1]
        self._unit_index = unit_index
        self._set_number(total / scale)

    def unit_label(self) -> str:
        return self.UNITS[self._unit_index][0]

    def set_unit(self, label: str) -> None:
        upper = str(label or "").strip().upper()
        for index, (name, _scale) in enumerate(self.UNITS):
            if name == upper:
                total = self.bytes_value()
                self._unit_index = index
                self._set_number(total / self.UNITS[index][1])
                return

    # ---- QAbstractSpinBox API -----------------------------------------------
    def setRange(self, minimum: float, maximum: float) -> None:  # noqa: N802
        self._maximum = max(0.0, float(maximum))
        self._set_number(self._value)

    def setSingleStep(self, step: float) -> None:  # noqa: N802
        self._step = max(0.01, float(step))

    def decimals(self) -> int:
        return self._decimals

    def setDecimals(self, decimals: int) -> None:  # noqa: N802
        self._decimals = max(0, min(3, int(decimals)))
        self._set_number(self._value)

    def value(self) -> float:
        return self._value

    def setValue(self, value: float) -> None:  # noqa: N802
        self._set_number(float(value))

    def cleanText(self) -> str:  # noqa: N802
        return self._text

    def text(self) -> str:
        return f"{self._text} {self.unit_label()}"

    def stepBy(self, steps: int) -> None:  # noqa: N802
        self._set_number(self._value + self._step * steps)

    def stepEnabled(self):  # noqa: N802
        enabled = QAbstractSpinBox.StepEnabledFlag(0)
        if self._value < self._maximum:
            enabled |= QAbstractSpinBox.StepEnabledFlag.StepUpEnabled
        if self._value > 0:
            enabled |= QAbstractSpinBox.StepEnabledFlag.StepDownEnabled
        return enabled

    def validate(self, text: str, position: int):  # noqa: N802
        cleaned = str(text).replace(",", ".").strip()
        if not cleaned:
            return QValidator.State.Intermediate, text, position
        allowed = set("0123456789.")
        if any(ch not in allowed for ch in cleaned):
            return QValidator.State.Invalid, text, position
        try:
            float(cleaned)
        except ValueError:
            return QValidator.State.Intermediate, text, position
        return QValidator.State.Acceptable, text, position

    def valueFromText(self, text: str) -> float:  # noqa: N802
        try:
            return float(str(text).replace(",", ".").strip())
        except ValueError:
            return 0.0

    def textFromValue(self, value: float) -> str:  # noqa: N802
        return _format_number(value, self._decimals)

    def wheelEvent(self, event) -> None:  # noqa: N802 - Qt API name
        if self.hasFocus():
            self.stepBy(1 if event.angleDelta().y() > 0 else -1)
            event.accept()
            return
        event.ignore()

    # ---- internal -----------------------------------------------------------
    def _set_number(self, value: float) -> None:
        value = max(0.0, min(self._maximum, float(value)))
        changed = value != self._value
        self._value = value
        self._text = _format_number(value, self._decimals)
        self.lineEdit().setText(self._text)
        if changed:
            self.valueChanged.emit(value)


def _format_number(value: float, decimals: int) -> str:
    text = f"{value:.{decimals}f}".rstrip("0").rstrip(".")
    return text or "0"


class SegmentedButtons(QWidget):
    """分段按钮：一组互斥的 ``QPushButton``，代替额外的标签页。"""

    currentChanged = pyqtSignal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Segmented")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: list[QPushButton] = []
        self._layout = row
        self._group.idClicked.connect(self._on_clicked)

    def add_item(self, label: str, tooltip: str = "") -> QPushButton:
        button = QPushButton(label)
        button.setObjectName("SegmentedButton")
        button.setCheckable(True)
        button.setAutoExclusive(False)
        if tooltip:
            button.setToolTip(tooltip)
        index = len(self._buttons)
        self._buttons.append(button)
        self._group.addButton(button, index)
        self._layout.addWidget(button)
        if index == 0:
            button.setChecked(True)
        return button

    def add_stretch(self) -> None:
        self._layout.addStretch(1)

    def count(self) -> int:
        return len(self._buttons)

    def button(self, index: int) -> QPushButton | None:
        if 0 <= index < len(self._buttons):
            return self._buttons[index]
        return None

    def current_index(self) -> int:
        for index, button in enumerate(self._buttons):
            if button.isChecked():
                return index
        return 0

    def set_current_index(self, index: int, *, notify: bool = True) -> None:
        if not (0 <= index < len(self._buttons)):
            return
        for position, button in enumerate(self._buttons):
            button.blockSignals(True)
            button.setChecked(position == index)
            button.blockSignals(False)
        if notify:
            self.currentChanged.emit(index)

    def _on_clicked(self, index: int) -> None:
        # 互斥组在点击时自动切换选中态；再点一次不会取消选中。
        self.currentChanged.emit(index)

    def clicked_index(self, button: QPushButton) -> int:
        for index, item in enumerate(self._buttons):
            if item is button:
                return index
        return -1


class CategoryPanel(QFrame):
    """左侧分类栏：外层 Panel + 标题行 + 一个“收起 / 展开分类”按钮。

    按钮只控制这一栏的宽度：收起后分类列表隐藏，只留一条窄标题条，再点
    一次还原原来的宽度。分类本身没有“全部展开 / 全部折叠”按钮，分组固定
    折叠显示。
    """

    collapsedChanged = pyqtSignal(bool)
    COLLAPSED_WIDTH = 48

    def __init__(
        self,
        title: str,
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Panel")
        self._expanded_minimum = 180
        self.setMinimumWidth(self._expanded_minimum)
        self._collapsed = False
        self._expanded_width = 0
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(12, 10, 12, 10)
        self.layout.setSpacing(8)
        self.header_row = QHBoxLayout()
        self.header_row.setSpacing(6)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("PanelTitle")
        self.header_row.addWidget(self.title_label)
        self.header_row.addStretch(1)
        self.toggle_button = QToolButton()
        self.toggle_button.setObjectName("CategoryToggle")
        self.toggle_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextOnly
        )
        self.toggle_button.setCheckable(True)
        self.toggle_button.toggled.connect(self._on_toggled)
        self.header_row.addWidget(self.toggle_button)
        self.layout.addLayout(self.header_row)
        self.body = QVBoxLayout()
        self.body.setSpacing(8)
        self.layout.addLayout(self.body, 1)
        # 首次显示就要有“收起”字样：_sync_toggle_text 只在 set_collapsed 里被
        # 调用过，不初始化的话按钮在第一次点击前是空白的。
        self._sync_toggle_text()

    # ---- collapse state ------------------------------------------------------
    def is_collapsed(self) -> bool:
        return self._collapsed

    def set_collapsed(self, collapsed: bool, *, width: int = 0) -> None:
        collapsed = bool(collapsed)
        if collapsed and not self._collapsed and self.isVisible():
            if self.minimumWidth() > self.COLLAPSED_WIDTH:
                self._expanded_minimum = self.minimumWidth()
            self._expanded_width = max(width, self.width())
        self._collapsed = collapsed
        button = getattr(self, "toggle_button", None)
        if button is not None:
            button.blockSignals(True)
            button.setChecked(collapsed)
            button.blockSignals(False)
        # 恢复配置时面板可能还没显示，宽度由页面在显示后统一应用。
        self._apply_state()

    def _sync_toggle_text(self) -> None:
        """收起时只留箭头（窄条里放不下文字），展开时显示文字。"""

        self.toggle_button.setText(">>" if self._collapsed else "<< 收起")
        self.toggle_button.setToolTip(
            "展开左侧分类栏" if self._collapsed else "收起左侧分类栏"
        )

    def _on_toggled(self, checked: bool) -> None:
        self.set_collapsed(checked)
        self.collapsedChanged.emit(checked)

    def _apply_state(self) -> None:
        self._sync_toggle_text()
        for index in range(self.body.count()):
            item = self.body.itemAt(index)
            if item is None:
                continue
            widget = item.widget()
            if widget is not None:
                widget.setVisible(not self._collapsed)
                continue
            child = item.layout()
            if child is not None:
                _set_layout_visible(child, not self._collapsed)
        if self._collapsed:
            self.title_label.setVisible(False)
            self.layout.setContentsMargins(6, 10, 6, 10)
            self.setMinimumWidth(self.COLLAPSED_WIDTH)
            self.setMaximumWidth(self.COLLAPSED_WIDTH)
            self.setSizePolicy(
                QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding
            )
        else:
            self.title_label.setVisible(True)
            self.layout.setContentsMargins(12, 10, 12, 10)
            self.setMaximumWidth(16777215)
            self.setMinimumWidth(self._expanded_minimum)
            self.setSizePolicy(
                QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding
            )
        self.updateGeometry()


def _set_layout_visible(layout, visible: bool) -> None:
    """递归显隐一个布局里的所有控件（收起分类栏时用）。"""

    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item is None:
            continue
        widget = item.widget()
        if widget is not None:
            widget.setVisible(visible)
            continue
        child = item.layout()
        if child is not None:
            _set_layout_visible(child, visible)


def enable_page_drag_scrolling(view: QAbstractItemView) -> None:
    """Left-drag scrolling for lists/tables that live inside a plain page."""

    grab_drag_scrolling(view)


class MouseWheelScrollFilter(QObject):
    """让鼠标滚轮到卡片/页面也能滚动，而不只是列表内部。

    Qt 默认把滚轮交给最内层能滚动的控件；一旦指针落在不可滚动的分组框、
    标签或按钮上，滚轮事件就停在那里。这个过滤器把滚轮交给最近的
    ``QScrollArea`` 页面，保证每个标签页都能用滚轮上下滑动。

    过滤器直接装在页面滚动区自己身上（不在 ``QApplication`` 上全局安装）：
    滚轮事件从最内层控件沿父链冒泡，页面滚动区总能看到；在全局安装会让
    Qt 在退出析构阶段偶发访问冲突。
    """

    _targets: dict[int, QScrollArea] = {}

    def __init__(self, area: QScrollArea) -> None:
        super().__init__(area)
        self._area = area
        # 触摸拖动只在视口上处理：视口是“没有内层滚动控件时的兜底目标”。
        self._touch_pos: QPoint | None = None

    @classmethod
    def register(cls, area: QScrollArea) -> "MouseWheelScrollFilter | None":
        """为页面滚动区装上滚轮 / 触摸转发（每个滚动区只装一次）。"""

        existing = getattr(area, "_wheel_filter", None)
        if existing is not None:
            return existing
        targets = cls._targets
        targets[id(area)] = area
        for child in area.findChildren(QWidget):
            targets[id(child)] = area
        filter_object = cls(area)
        area._wheel_filter = filter_object
        area.installEventFilter(filter_object)
        # 触摸事件默认只送给声明了 WA_AcceptTouchEvents 的祖先。挂在视口上
        # 就能接住“落在卡片/标签/按钮上”的单指拖动，同时不会与内层列表的
        # QScroller 抢事件（内层列表接受触摸后事件不会继续传到视口）。
        viewport = area.viewport()
        if viewport is not None:
            viewport.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, True)
            viewport.installEventFilter(filter_object)
        # 监听页面里的所有子控件：内容控件收到滚轮时也转给页面。
        # （子控件可以是后加进来的，Qt 会一直把它们的事件送到这个过滤器。）
        for child in area.findChildren(QWidget):
            child.installEventFilter(filter_object)
        return filter_object

    @classmethod
    def _forget(cls, target_id: int) -> None:
        cls._targets.pop(target_id, None)

    @classmethod
    def shutdown(cls) -> None:
        """程序退出前清空登记表（见 MainWindow.closeEvent）。"""

        cls._targets.clear()

    @classmethod
    def _area_for(cls, widget: QWidget) -> QScrollArea | None:
        """沿父链找到 widget 所属的页面滚动区（没有则 None）。"""

        try:
            current: QWidget | None = widget.parentWidget()
            while current is not None:
                if current is not widget:
                    registered = cls._targets.get(id(current))
                    if registered is not None and registered is current:
                        return registered
                current = current.parentWidget()
        except RuntimeError:
            return None
        return None

    def _handle_wheel(self, obj: QWidget, event) -> bool:
        """按“最内层可滚控件优先”的规则滚动，返回事件是否被消耗。"""

        if sip.isdeleted(obj):
            return False
        area: QScrollArea | None = obj if isinstance(obj, QScrollArea) else None
        if area is None:
            area = self._area if not sip.isdeleted(self._area) else None
        if area is None or sip.isdeleted(area) or area.widget() is None:
            return False
        delta = event.angleDelta().y()
        if delta == 0:
            delta = event.pixelDelta().y()
        if delta == 0:
            return False
        # 滚轮一格是 120；按像素滚动，一格约 60 像素。
        step = int(delta / 120 * 60) or (1 if delta > 0 else -1)

        # 指针所在的列表 / 表格自己还能滚：只滚它，外层页面不动。
        inner = self._inner_scroll_area(obj, area)
        if inner is not None:
            bar = inner.verticalScrollBar()
            if bar is not None and bar.minimum() != bar.maximum():
                value = max(bar.minimum(), min(bar.maximum(), bar.value() - step))
                if value != bar.value():
                    bar.setValue(value)
                    return True
                # 已经滚到尽头：也不要带着页面一起走。
                return True

        bar = area.verticalScrollBar()
        if bar is None or bar.minimum() == bar.maximum():
            return False
        value = max(bar.minimum(), min(bar.maximum(), bar.value() - step))
        if value == bar.value():
            return False
        bar.setValue(value)
        return True

    @staticmethod
    def _inner_scroll_area(
        widget: QWidget, area: QScrollArea
    ) -> QAbstractItemView | None:
        """widget 上方最近的、可滚动的列表 / 表格（没有则 None）。"""

        current: QWidget | None = widget
        while current is not None and current is not area:
            if isinstance(current, (QHeaderView, QScrollBar)):
                current = current.parentWidget()
                continue
            if isinstance(current, QAbstractItemView):
                return current
            current = current.parentWidget()
        return None

    @staticmethod
    def _is_tab_bar_target(widget: QWidget) -> bool:
        """落点是否属于标签栏（QTabBar 及其关闭按钮）。

        标签栏必须保持静止：既不能滚动它自己，也不能借它把外层页面带着滚。
        向上遍历时遇到列表 / 滚动区 / 标签页控件即停，避免把标签页里的普通
        内容误判成标签栏。
        """

        current: QWidget | None = widget
        while current is not None:
            if isinstance(current, QTabBar):
                return True
            if isinstance(current, (QAbstractItemView, QScrollArea, QTabWidget)):
                return False
            current = current.parentWidget()
        return False

    def _touch_scroll_bar(self, pos: QPoint) -> QScrollBar | None:
        """按手指落点挑滚动条；标签栏保持静止，列表优先，页面兜底。"""

        area = self._area
        if sip.isdeleted(area):
            return None
        current: QWidget | None = QApplication.widgetAt(pos)
        # 上一轮把过滤器装到了标签栏上。落点在标签栏时，原逻辑会一路向上
        # 走到外层页面的滚动条，手指在列表上的滑动就会把标签栏连同整页一起
        # 带动。标签栏区域一律不返回滚动条，让它保持静止。
        # 注意：widgetAt 在手指滑出窗口时返回 None，这时必须保留原来的兜底
        # 行为（滚本页），否则“页面空白可滚”会被误伤。
        if current is not None and self._is_tab_bar_target(current):
            return None
        while current is not None and current is not area:
            # QHeaderView 继承 QAbstractItemView，但它自己的滚动条永远是空
            # 范围；点在表头上应该滚整张表，不能停在这个假滚动条上。
            if isinstance(current, (QHeaderView, QScrollBar)):
                current = current.parentWidget()
                continue
            if isinstance(current, QAbstractItemView):
                return current.verticalScrollBar()
            if isinstance(current, QScrollArea) and current is not area:
                return current.verticalScrollBar()
            current = current.parentWidget()
        return area.verticalScrollBar()

    def _handle_touch(self, obj: QWidget, event) -> bool:
        """单指拖动：只驱动一条滚动条，不把内层列表的滑动带给外层页面。"""

        if sip.isdeleted(self._area):
            return False
        event_type = event.type()
        if event_type == QEvent.Type.TouchBegin:
            points = event.points()
            if len(points) != 1:
                # 多指（缩放等）不处理，交给平台默认行为。
                event.ignore()
                return False
            # 用全局坐标：QEventPoint.position() 是相对事件接收者的局部坐标，
            # 过滤器可能挂在不同层级的控件上，全局坐标才有一致的含义。
            global_pos = points[0].globalPosition()
            self._touch_pos = QPoint(int(global_pos.x()), int(global_pos.y()))
            event.accept()
            return True
        if event_type == QEvent.Type.TouchUpdate:
            if self._touch_pos is None:
                return False
            points = event.points()
            if len(points) != 1:
                # 单指转多指的中间态：显式忽略，与多指 TouchBegin 语义一致，
                # 放行给平台处理多指手势。
                event.ignore()
                return True
            global_pos = points[0].globalPosition()
            current = QPoint(int(global_pos.x()), int(global_pos.y()))
            # 手指上移（y 变小）对应内容向下滚，所以滚动条取相反数。
            delta = current.y() - self._touch_pos.y()
            self._touch_pos = current
            bar = self._touch_scroll_bar(current)
            if bar is None:
                # 落点在标签栏等应保持静止的区域：消耗事件但不滚动任何东西。
                event.accept()
                return True
            if bar.minimum() != bar.maximum():
                value = max(bar.minimum(), min(bar.maximum(), bar.value() - delta))
                if value != bar.value():
                    bar.setValue(value)
            event.accept()
            return True
        if event_type in (QEvent.Type.TouchEnd, QEvent.Type.TouchCancel):
            self._touch_pos = None
            event.accept()
            return True
        return False

    def eventFilter(self, obj, event):  # noqa: N802 (Qt API name)
        if not isinstance(obj, QWidget):
            return False
        event_type = event.type()
        if event_type in (
            QEvent.Type.TouchBegin,
            QEvent.Type.TouchUpdate,
            QEvent.Type.TouchEnd,
            QEvent.Type.TouchCancel,
        ):
            try:
                return self._handle_touch(obj, event)
            except RuntimeError:
                self._touch_pos = None
                return False
        if event_type != QEvent.Type.Wheel:
            return False
        # 标签栏上的滚轮也不驱动滚动：否则 QTabBar 会自己横向滚动标签，
        # 或者把外层页面带着一起动。与触摸路径保持一致，标签栏始终静止。
        if self._is_tab_bar_target(obj):
            event.accept()
            return True
        try:
            return self._handle_wheel(obj, event)
        except RuntimeError:
            # 控件在事件派发过程中被销毁（多标签页关闭、程序退出时常见）：
            # 丢掉这条登记即可，绝不让异常穿过事件过滤器。
            self._targets.pop(id(obj), None)
            return False


def install_page_wheel_scrolling(area: QScrollArea) -> None:
    """为可滚动页面安装滚轮转发（只装一次）。"""

    MouseWheelScrollFilter.register(area)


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
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self.layout = QVBoxLayout(self.content)
        self.layout.setContentsMargins(2, 10, 2, 4)
        self.layout.setSpacing(10)
        self.setWidget(self.content)
        # 页面不再 grabTouchGesture：内层列表各自带 QScroller，若页面也戴一个，
        # 同一次手指拖动会同时驱动两层滚动条，表现为来回回弹的抖动。
        # 单指拖页面由 MouseWheelScrollFilter 在视口上直接处理。

    def showEvent(self, event) -> None:  # noqa: N802 (Qt API name)
        super().showEvent(event)
        if not getattr(self, "_wheel_installed", False):
            self._wheel_installed = True
            # 内容在构造后才填充，第一次显示时再统一安装滚轮 / 触摸转发。
            install_page_wheel_scrolling(self)


class WrapLabel(QLabel):
    """A wrapping label whose minimum height really fits its text.

    ``QLabel`` with ``setWordWrap(True)`` reports the height for its *size
    hint* width.  Inside a horizontally stretched row the layout instead uses
    the bare minimum size hint (one text line), so long hints get clipped to
    a single line when the window is small.  Reporting the wrapped height as
    the minimum size hint keeps such labels readable.
    """

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setWordWrap(True)
        policy = self.sizePolicy()
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt API name)
        hint = super().minimumSizeHint()
        width = self.width()
        if width <= 0:
            width = self.sizeHint().width()
        if width <= 0:
            return hint
        height = self.heightForWidth(width)
        if height <= 0:
            return hint
        # minimumSizeHint 不能小于一行，否则布局会继续压扁文字。
        return QSize(hint.width(), max(hint.height(), height))

    def hasHeightForWidth(self) -> bool:  # noqa: N802 (Qt API name)
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802 (Qt API name)
        margins = self.contentsMargins()
        inner = max(0, width - margins.left() - margins.right())
        if inner <= 0:
            return super().heightForWidth(width)
        rect = self.fontMetrics().boundingRect(
            QRect(0, 0, inner, 10000),
            int(Qt.TextFlag.TextWordWrap) | int(Qt.AlignmentFlag.AlignLeft),
            self.text(),
        )
        return rect.height() + margins.top() + margins.bottom()


class StableLabel(QLabel):
    """A label whose changing text never reflows the surrounding layout.

    The copy progress counters change on every tick.  A plain ``QLabel``
    returns a new size hint for every value, so the whole progress card
    grows and shrinks while files are being copied.  This label reports a
    zero-width minimum size hint and elides long text instead.
    """

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full_text = ""
        self.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.setText(text)

    def setText(self, text: str | None) -> None:  # noqa: N802 (Qt API name)
        self._full_text = "" if text is None else str(text)
        self.setToolTip(self._full_text)
        self._apply_elided_text()

    def text(self) -> str:
        return self._full_text

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt API name)
        return QSize(0, self.fontMetrics().height())

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt API name)
        return QSize(0, self.fontMetrics().height())

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt API name)
        super().resizeEvent(event)
        self._apply_elided_text()

    def _apply_elided_text(self) -> None:
        if not hasattr(self, "_full_text"):
            return
        width = max(0, self.width() - 2)
        if not self._full_text or width <= 0:
            rendered = self._full_text
        else:
            rendered = self.fontMetrics().elidedText(
                self._full_text, Qt.TextElideMode.ElideMiddle, width
            )
        if QLabel.text(self) != rendered:
            QLabel.setText(self, rendered)


def layout_item_min_height(widget: QWidget) -> int:
    """外层布局里一个控件需要的最小高度。

    栈（QStackedWidget）的 minimumSizeHint 只报一个很小的值，内容页面真正
    需要的 400px 在子页面上；这里对栈按“当前子页需要的高度”算。
    """

    minimum = max(widget.minimumHeight(), widget.minimumSizeHint().height())
    if isinstance(widget, QStackedWidget):
        page = widget.currentWidget()
        if page is not None:
            needed = getattr(page, "layoutMinimumHeight", None)
            if needed is not None:
                minimum = max(minimum, needed())
            minimum = max(minimum, page.sizeHint().height())
    return minimum


class PlainPage(QWidget):
    """A tab page that keeps its own scroll area.

    The page is a plain widget (tabs draw it directly), but the layout inside
    lives in a ``QScrollArea`` so that **every** control on every tab can be
    moved up and down.  Contained lists/tables keep their own scrollbars and
    win while the wheel is over them; everywhere else the wheel goes to the
    page scroller.

    嵌在别的可滚动页面里时，本页按内容高度排版（列表 400px 等），装不下
    就由自己的滚动区滚动；外层布局请求的是 ``layoutMinimumHeight()``。
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TabPage")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("PageScrollArea")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.scroll_area.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.scroll_area.setSizeAdjustPolicy(
            QScrollArea.SizeAdjustPolicy.AdjustIgnored
        )
        self.scroll_area.viewport().setAutoFillBackground(False)
        self.scroll_area.setStyleSheet(
            "QScrollArea#PageScrollArea { background: transparent; }"
        )
        content = QWidget()
        content.setObjectName("TabPage")
        # 内容按“首选高度”排布：控件够多时内容变高、页面出现滚动条；
        # 控件少时也铺满视口（由滚动区拉伸），列表/表格仍能撑开。
        # 用 Preferred 而不是 MinimumExpanding，列表的 400px 最小高度
        # 才不会被页面抬高成“视口高度”。
        content.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred
        )
        self.layout = QVBoxLayout(content)
        self.layout.setContentsMargins(2, 10, 2, 2)
        self.layout.setSpacing(8)
        self.scroll_area.setWidget(content)
        self._outer_layout = outer
        # 固定区：放在滚动区上方 / 下方，窗口再矮也始终可见。
        self.header_layout: QVBoxLayout | None = None
        self.footer_layout: QVBoxLayout | None = None
        outer.addWidget(self.scroll_area, 1)
        # 与 ScrollPage 一样：页面本身不装 QScroller，避免和内层列表的
        # 滚动手势叠加造成抖动；触摸由滚轮过滤器在视口上统一处理。

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt API name)
        """页面自己不需要最小高度：内容装不下时由页面滚动区滚动。"""

        return QSize(0, 0)

    def layoutMinimumHeight(self) -> int:
        """内容需要的高度：按控件自身的最小高度累加（列表 400px 等）。

        不能直接问布局的 ``totalMinimumSize()``：布局的最小尺寸又取决于本页
        报告的 sizeHint，会绕回自身。这里按“每个控件自己的最小高度”算，
        再加上内边距和间距。
        """

        content = self.scroll_area.widget()
        if content is None:
            return 0
        layout = content.layout()
        if layout is None:
            return 0
        margins = layout.contentsMargins()
        total = margins.top() + margins.bottom()
        visible = 0
        for index in range(layout.count()):
            item = layout.itemAt(index)
            if item is None:
                continue
            # QWidgetItem 不是 QWidget 子类，必须从 widget() 取（不能 isinstance）。
            widget = item.widget()
            if widget is not None:
                if widget.isHidden():
                    continue
                total += layout_item_min_height(widget)
                visible += 1
                continue
            child = item.layout()
            if child is not None:
                height = child.totalMinimumSize().height()
                if height <= 0:
                    continue
                total += height
                visible += 1
        if visible > 1:
            total += layout.spacing() * (visible - 1)
        return total

    @staticmethod
    def _item_layout_height(layout) -> int:
        """子布局（一行/一组控件）需要的最小高度。"""

        height = layout.totalMinimumSize().height()
        if height > 0:
            return height
        tallest = 0
        for index in range(layout.count()):
            item = layout.itemAt(index)
            if item is None:
                continue
            widget = item.widget()
            if widget is not None:
                tallest = max(tallest, widget.minimumHeight())
        return tallest

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt API name)
        """页面需要的高度按内容算（列表 400px 等），而不是视口高度。

        ``QScrollArea`` 默认只报告视口大小；嵌在可滚动页面里时，外层就会
        把本页压成“正好铺满”，内层列表被挤扁。报告内容高度后，内层页面
        才会出现自己的滚动条，列表也能保住 400px。
        """

        hint = super().sizeHint()
        return QSize(hint.width(), max(hint.height(), self.layoutMinimumHeight()))

    def add_fixed_header(self) -> QVBoxLayout:
        """创建一个不随页面滚动的顶部区域，返回它的布局。"""

        if self.header_layout is not None:
            return self.header_layout
        wrapper = QWidget()
        wrapper.setObjectName("PageFixedHeader")
        # 固定区按内容高度占位，不被下面的滚动区抢走高度。
        wrapper.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(2, 10, 2, 6)
        layout.setSpacing(6)
        self._outer_layout.insertWidget(0, wrapper)
        self.header_layout = layout
        return layout

    def add_fixed_footer(self) -> QVBoxLayout:
        """创建一个不随页面滚动的底部区域，返回它的布局。"""

        if self.footer_layout is not None:
            return self.footer_layout
        wrapper = QWidget()
        wrapper.setObjectName("PageFixedFooter")
        wrapper.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(2, 4, 2, 2)
        layout.setSpacing(6)
        self._outer_layout.addWidget(wrapper)
        self.footer_layout = layout
        return layout

    def showEvent(self, event) -> None:  # noqa: N802 (Qt API name)
        super().showEvent(event)
        if not getattr(self, "_wheel_installed", False):
            self._wheel_installed = True
            install_page_wheel_scrolling(self.scroll_area)


class HorizontalOnlyScrollArea(QScrollArea):
    """只上下内容的普通滚动区：不给滚动条留左右平移的余地。"""

    def wheelEvent(self, event) -> None:  # noqa: N802 (Qt API name)
        delta = event.angleDelta()
        if delta.x() and abs(delta.x()) > abs(delta.y()):
            event.accept()
            return
        super().wheelEvent(event)


class ContentStack(QStackedWidget):
    """报告“内层页面布局需要的高度”，而不是只按当前页的 sizeHint 算。

    ``QStackedWidget`` 的缺省 sizeHint 是当前页 sizeHint 的最大值；内层页面
    带 400px 列表时，布局真正需要的最小尺寸更大，缺省实现会把它算丢，
    外层就把页面压扁。
    """

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt API name)
        hint = super().sizeHint()
        page = self.currentWidget()
        needed = 0
        if page is not None:
            # page.layout 是 PlainPage 自己起名的普通属性，不是 Qt 的
            # layout() 方法；优先用页面自己算的“内容需要的高度”
            # （按控件最小高度累加），避免布局最小尺寸绕回 sizeHint。
            needed_height = getattr(page, "layoutMinimumHeight", None)
            if needed_height is not None:
                needed = needed_height()
            page_layout = getattr(page, "layout", None)
            if callable(page_layout):
                page_layout = None
            if page_layout is not None:
                needed = max(needed, page_layout.totalMinimumSize().height())
            needed = max(needed, page.sizeHint().height())
        return QSize(hint.width(), max(hint.height(), needed))


class _RunTabBar(QTabBar):
    """任务标签栏：按任务状态给标签铺底色。

    Qt 的样式表不能按“单个标签的数据”上色，所以底色由这里自绘：
    运行中 = 淡绿，停止中/已停止/失败 = 浅红，已结束 = 白。
    样式表里 RunTabs 的标签背景改成透明，自绘的颜色才不会被盖住。
    """

    STATE_COLORS = {
        "running": "#E4F7EA",   # 运行中：淡绿
        "stopping": "#FCE8E8",  # 停止中：浅红
        "canceled": "#FCE8E8",  # 已停止：浅红
        "failed": "#FCE8E8",    # 失败：浅红
        "done": "#FFFFFF",      # 已结束：白
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._states: dict[str, str] = {}

    def set_states(self, states: dict[str, str]) -> None:
        if states == self._states:
            return
        self._states = dict(states)
        self.update()

    def state_color(self, index: int) -> str:
        key = str(self.tabData(index) or "")
        return self.STATE_COLORS.get(self._states.get(key, ""), "")

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        for index in range(self.count()):
            color = self.state_color(index)
            if not color:
                continue
            rect = self.tabRect(index)
            if rect.isEmpty():
                continue
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(QRectF(rect).adjusted(1, 2, -1, 0), 9, 9)
        painter.end()
        super().paintEvent(event)


class RunTabs(QTabWidget):
    """同时运行的多个任务：每个任务一个可关闭的标签页。

    标签的 tabData 保存任务 key；右上角常驻“停止当前 / 清除已结束”两个小按钮，
    关闭标签页 = 停止该任务（由页面在 ``remove(key)`` 时调用 ``on_close``）。
    """

    def __init__(
        self,
        *,
        close_tip: str = "关闭标签页会停止这个任务",
        on_close=None,
        add_tools: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("RunTabs")
        # 自绘标签底色（运行 / 停止 / 结束）。
        self.setTabBar(_RunTabBar(self))
        self.setDocumentMode(True)
        self.setMovable(False)
        self.setTabsClosable(False)
        self.setUsesScrollButtons(True)
        # 任务标签页的名称一律完整显示，挤不下时出现左右滚动按钮。
        self.setElideMode(Qt.TextElideMode.ElideNone)
        # 页面实现的“关闭前确认/停止”，由 tabCloseRequested 触发。
        self.close_requested = None
        self._on_close = on_close
        self._closing: set[str] = set()
        # 最小高度 = 标签栏 + 一屏进度区：窗口缩到最小时，进度条仍要可见，
        # 列表由页面自己的滚动区承载。原先 64px 只够标签栏，进度条会被挤走；
        # 而让 minimumSizeHint 跟着 400px 列表走又会撑破整个主窗口布局。
        self.setMinimumHeight(190)
        self.tabCloseRequested.connect(self._on_tab_close_requested)
        tab_bar = self.tabBar()
        tab_bar.setToolTip(close_tip)
        tab_bar.setDrawBase(False)
        # qss 只给关闭按钮画背景，叉图标必须显式设置一次。
        # 单一标准叉图标、不叠加文字兜底，保持简洁。
        self._close_icon = QApplication.style().standardIcon(
            QStyle.StandardPixmap.SP_TitleBarCloseButton
        )
        tab_bar.setElideMode(Qt.TextElideMode.ElideNone)
        tab_bar.setExpanding(False)
        self.stop_button: QPushButton | None = None
        self.clear_button: QPushButton | None = None
        self._tools_layout: QHBoxLayout | None = None
        self._tools_widget: QWidget | None = None
        if add_tools:
            tools = QWidget()
            tools_layout = QHBoxLayout(tools)
            tools_layout.setContentsMargins(0, 2, 4, 0)
            tools_layout.setSpacing(4)
            self._tools_layout = tools_layout
            self._tools_widget = tools
            self.stop_button = QPushButton("停止当前")
            self.stop_button.setObjectName("TabToolButton")
            self.stop_button.setToolTip("停止正在显示的标签页对应的任务")
            self.stop_button.setEnabled(False)
            self.clear_button = QPushButton("清除已结束")
            self.clear_button.setObjectName("TabToolButton")
            self.clear_button.setToolTip("关闭所有已经结束或已失败的标签页")
            self.clear_button.setEnabled(False)
            tools_layout.addWidget(self.stop_button)
            tools_layout.addWidget(self.clear_button)
            self.setCornerWidget(tools, Qt.Corner.TopRightCorner)
            tools.show()

    def add_corner_widget(self, widget: QWidget) -> None:
        """把一个按钮放进标签栏右上角（如“筛选”）。

        以前复制结果页在标签栏上方单独留一整行放“筛选”按钮，标签上面因此
        空出一大块。并进标签栏后，这行空白直接消失；按钮随标签栏一起显隐，
        没有任务时也不会占位。
        """

        if self._tools_layout is None:
            tools = QWidget()
            tools_layout = QHBoxLayout(tools)
            tools_layout.setContentsMargins(0, 2, 4, 0)
            tools_layout.setSpacing(4)
            self._tools_layout = tools_layout
            self._tools_widget = tools
            self.setCornerWidget(tools, Qt.Corner.TopRightCorner)
            tools.show()
        self._tools_layout.insertWidget(0, widget)
        widget.show()

    # ---- tab buttons -------------------------------------------------------
    def _close_button(self, index: int, text: str) -> QToolButton:
        """单一的叉图标关闭按钮：点击时请求关闭对应标签页。

        根因修复：本类用 ``setTabsClosable(False)`` 自己管理关闭按钮，
        ``QTabBar`` 因此不会发出 ``tabCloseRequested``。此前这里只摆了一个
        图标按钮，却从未连接 ``clicked``，于是点了叉没有任何反应。现在把
        按钮点击接到 ``_on_tab_close_requested``（它会走确认/停止回调并移除
        标签页），与需求 2 一并修复。
        """

        button = QToolButton()
        button.setObjectName("TabCloseButton")
        button.setToolTip(text)
        button.setIcon(self._close_icon)
        button.setIconSize(QSize(11, 11))
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        # 按 key 反查当前索引，而不是固定 index：关闭前面的标签后位置会变，
        # 固定索引会点错任务。
        bar = self.tabBar()
        key = str(bar.tabData(index) or "")
        button.clicked.connect(
            lambda: self._on_tab_close_requested(self.index_of(key))
        )
        return button

    def _set_tab_title(self, index: int, title: str) -> None:
        """标签文字完整显示：不省略，挤不下时用标签栏的左右滚动按钮。"""

        self.setTabText(index, title)
        bar = self.tabBar()
        tip = bar.tabToolTip(index)
        if not tip:
            bar.setTabToolTip(index, title)

    def apply_tab_close_buttons(self) -> None:
        """给每个可关闭的标签页装上“看得到的叉”，占位标签页不装。

        Qt 的 ``setTabsClosable(True)`` 会给**每一个**标签页（包括隐蔽的
        占位页）自动创建没有图标的关闭按钮；一旦 qss 写了
        ``QTabBar::close-button``，这些按钮就只剩空白块。这里改为自己管理：
        只有真正的任务标签页在右侧放一个带图标的关闭按钮。
        """

        bar = self.tabBar()
        position = QTabBar.ButtonPosition.RightSide
        for index in range(self.count()):
            key = str(bar.tabData(index) or "")
            button = bar.tabButton(index, position)
            if not key:
                # 占位页（没有任务名）不可关闭，也不显示任何按钮。
                if button is not None:
                    bar.setTabButton(index, position, None)
                continue
            if button is not None:
                try:
                    if not button.icon().isNull():
                        continue
                except RuntimeError:
                    pass
            bar.setTabButton(
                index,
                position,
                self._close_button(index, "关闭这个标签页会停止对应的任务"),
            )

    def showEvent(self, event) -> None:  # noqa: N802 (Qt API name)
        super().showEvent(event)
        # 样式表可能在本控件构造之后才应用（Qt 会重建标签栏按钮），
        # 每次显示时补一次，保证叉始终可见。
        self.apply_tab_close_buttons()

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt API name)
        """按“当前标签页需要的空间 + 标签栏”给出高度。

        缺省实现只看当前页的最小尺寸提示，嵌在可滚动页面里时会被拉高到
        整个视口、而不是按内容（列表的 400px）算高度，外层页面因此永远
        不出现滚动条、控件反被挤扁。这里直接把标签页需要的空间报出来。

        普通运行页（``PlainPage``）自己带滚动区，它需要多少就报多少；
        它装不下时由自己滚动，所以这里的数值不会让窗口被迫放大。
        """

        hint = QTabWidget.sizeHint(self)
        index = self.currentIndex()
        page = self.widget(index) if index >= 0 else None
        if page is None:
            return QSize(hint.width(), self.minimumHeight())
        needed = max(page.minimumSizeHint().height(), page.sizeHint().height())
        frame = self.tabBar().sizeHint().height() + 10
        return QSize(hint.width(), max(self.minimumHeight(), needed + frame))

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt API name)
        """最小尺寸只保留标签栏 + 进度区，不把内层 400px 列表算进主窗口。

        运行页自己带滚动区，列表装不下时由它自己滚动；若这里按 page.sizeHint()
        报最小高度，主窗口的最小尺寸会被抬到 900px 以上，小窗口下各页被强行
        拉伸、互相挤压，进度条反而跑出视口。
        """

        hint = super().minimumSizeHint()
        return QSize(
            hint.width(), max(hint.height(), self.minimumHeight())
        )

    # ---- helpers -----------------------------------------------------------
    def keys(self) -> list[str]:
        bar = self.tabBar()
        return [str(bar.tabData(index) or "") for index in range(self.count())]

    def page(self, key: str) -> QWidget | None:
        index = self.index_of(key)
        return self.widget(index) if index >= 0 else None

    def index_of(self, key: str) -> int:
        bar = self.tabBar()
        for index in range(self.count()):
            if str(bar.tabData(index) or "") == key:
                return index
        return -1

    def current_key(self) -> str:
        index = self.currentIndex()
        if index < 0:
            return ""
        return str(self.tabBar().tabData(index) or "")

    def add_run(self, key: str, title: str, page: QWidget, tooltip: str = "") -> int:
        index = self.addTab(page, title)
        self.tabBar().setTabData(index, key)
        if tooltip:
            self.setTabToolTip(index, tooltip)
        self.apply_tab_close_buttons()
        self.setCurrentIndex(index)
        self._sync_tools()
        return index

    def set_title(self, key: str, title: str, tooltip: str = "") -> None:
        index = self.index_of(key)
        if index < 0:
            return
        if self.tabText(index) != title:
            self._set_tab_title(index, title)
        if tooltip:
            self.setTabToolTip(index, tooltip)

    def show_page(self, key: str) -> bool:
        index = self.index_of(key)
        if index < 0:
            return False
        self.setCurrentIndex(index)
        return True

    def remove(self, key: str, *, notify: bool = True) -> bool:
        index = self.index_of(key)
        if index < 0:
            return False
        page = self.widget(index)
        self._closing.add(key)
        try:
            self.removeTab(index)
        finally:
            self._closing.discard(key)
        if page is not None:
            page.setParent(None)
            page.deleteLater()
        if notify and self._on_close is not None:
            self._on_close(key)
        self._sync_tools()
        return True

    def _on_tab_close_requested(self, index: int) -> None:
        if not (0 <= index < self.count()):
            return
        key = str(self.tabBar().tabData(index) or "")
        if not key or key in self._closing:
            return
        if self.close_requested is not None:
            self.close_requested(key)
            return
        self.remove(key)

    def _sync_tools(self) -> None:
        corner = self.cornerWidget(Qt.Corner.TopRightCorner)
        if corner is not None:
            corner.show()
        if self.stop_button is not None:
            self.stop_button.setEnabled(bool(self.current_key()))

    # ---- empty-state overlay ------------------------------------------------
    def set_empty_overlay(self, label: QLabel) -> None:
        """用一行居中的提示盖住整个标签页区（没有任务时）。

        提示不进页面布局，只在 ``RunTabs`` 的区域内浮动，因此不会在页面上
        留下一块固定高度的空白。
        """

        parent = self.parentWidget()
        if parent is not None and label.parentWidget() is not parent:
            label.setParent(parent)
        self._empty_overlay = label
        label.setVisible(not self.keys())
        # 初始为空时不要占用任务区的最小高度，避免结果页上方留出空白。
        self.setMinimumHeight(190 if self.keys() else 0)
        self._place_empty_overlay()

    def _place_empty_overlay(self) -> None:
        label = getattr(self, "_empty_overlay", None)
        if label is None or self.parentWidget() is None:
            return
        label.setGeometry(self.geometry())

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt API name)
        super().resizeEvent(event)
        self._place_empty_overlay()

    def moveEvent(self, event) -> None:  # noqa: N802 (Qt API name)
        super().moveEvent(event)
        self._place_empty_overlay()

    def update_empty_overlay(self) -> None:
        """任务有无变化后同步提示的显隐与位置。

        空状态提示层已经移除（它只是一块透明控件，会挡住控件调试的点击），
        没有任务时只收起标签栏；有任务时恢复高度。
        """

        label = getattr(self, "_empty_overlay", None)
        has_tabs = bool(self.keys())
        if label is not None:
            label.setVisible(not has_tabs)
        self.tabBar().setVisible(has_tabs)
        if has_tabs:
            self.setMinimumHeight(190)
            if label is not None:
                label.raise_()
        else:
            self.setMinimumHeight(0)
            self._place_empty_overlay()

    def set_states(self, states: dict[str, str]) -> None:
        """更新每个任务标签的状态（用于按状态上色）。"""

        bar = self.tabBar()
        if isinstance(bar, _RunTabBar):
            bar.set_states(states)


class FilterMenuButton(QToolButton):
    """把一整套筛选控件收进一个按钮，点开后从顶部弹出筛选面板。

    页面只占一行：按钮显示“筛选”或“筛选 · 已启用”，原来的筛选栏不再常驻，
    把纵向空间留给结果列表。面板右边缘对齐按钮右边缘、向左展开，避免贴右侧
    的按钮把面板推出屏幕。
    """

    POPUP_MIN_WIDTH = 360

    def __init__(
        self,
        title: str = "筛选",
        *,
        summary: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("FilterMenuButton")
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        # 单击直接展开筛选面板：不再挂菜单（挂菜单时第一下只会弹出
        # “打开筛选面板”，要点第二下才真正打开，等于多一次点击）。
        self.setPopupMode(QToolButton.ToolButtonPopupMode.DelayedPopup)
        self._base_title = title
        self._summary = summary
        self.setText(title)
        popup = QWidget(self, Qt.WindowType.Popup)
        popup.setObjectName("FilterPopup")
        popup.setMinimumWidth(self.POPUP_MIN_WIDTH)
        self._popup = popup
        self.layout = QVBoxLayout(popup)
        self.layout.setContentsMargins(14, 12, 14, 12)
        self.layout.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("PanelTitle")
        head.addWidget(self.title_label)
        self._summary_label = QLabel(summary)
        self._summary_label.setObjectName("HintLabel")
        self._summary_label.setWordWrap(True)
        head.addWidget(self._summary_label, 1)
        self.layout.addLayout(head)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.popup_clear_button = QPushButton("清除筛选")
        self.popup_clear_button.setObjectName("GhostButton")
        self.popup_close_button = QPushButton("收起")
        self.popup_close_button.setObjectName("GhostButton")
        row.addStretch(1)
        row.addWidget(self.popup_clear_button)
        row.addWidget(self.popup_close_button)
        self._closing_row = row
        self.popup_clear_button.clicked.connect(self.close_popup)
        self.popup_close_button.clicked.connect(self.close_popup)
        # 单击按钮 = 打开筛选面板（一步到位）。
        self.clicked.connect(self.open_popup)

    @property
    def popup(self) -> QWidget:
        return self._popup

    def set_body(self, widget: QWidget) -> None:
        """筛选控件放在标题行与底部按钮之间。"""

        self.layout.insertWidget(1, widget)
        self.layout.addLayout(self._closing_row)

    def set_active(self, active: bool) -> None:
        self.setProperty("active", bool(active))
        self.setText(self._base_title + (" · 已筛选" if active else ""))
        style = self.style()
        style.unpolish(self)
        style.polish(self)
        self.update()

    def open_popup(self) -> None:
        """面板上沿对齐按钮上沿，右边缘对齐按钮右边缘，向左展开。

        “筛选”按钮在页面右侧，面板如果从左边缘向右张会越过窗口甚至屏幕，
        所以改成向左张：宽度取 360 到窗口宽度的 1/2 之间，并夹在当前屏幕可用
        区域的左边界内，避免贴边时被裁掉。
        """

        self._popup.ensurePolished()
        window = self.window()
        width = max(
            self.POPUP_MIN_WIDTH,
            min(520, int(window.width() * 0.5), window.width() - 40),
        )
        self._popup.resize(width, self._popup.sizeHint().height())
        popup_width = self._popup.width()
        popup_height = self._popup.height()
        button_top_left = self.mapToGlobal(QPoint(0, 0))
        button_top_right = self.mapToGlobal(QPoint(self.width() - 1, 0))
        # 右对齐：面板右边缘 = 按钮右边缘（+2 像素贴边），于是整块向左张开。
        x = button_top_right.x() + 1 + 2 - popup_width
        y = button_top_left.y() + self.height() + 2
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            max_x = available.right() - 4 - popup_width
            min_x = available.left() + 4
            if x > max_x:
                x = max_x
            if x < min_x:
                x = min_x
            if y + popup_height > available.bottom() - 4:
                # 下方放不下时向上翻，仍保持右对齐。
                y = max(
                    available.top() + 4,
                    button_top_left.y() - popup_height - 2,
                )
        self._popup.move(x, y)
        self._popup.show()
        self._popup.raise_()

    def close_popup(self) -> None:
        self._popup.hide()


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

    @property
    def scheduled_count(self) -> int:
        return sum(1 for record in self.records if record.is_schedule)


class RecordTree(HistoryTree):
    """搜索记录左栏：分组 → 每次运行 两层结构。

    分组能像普通目录一样逐级展开 / 折叠（点左侧箭头或双击分组），但没有
    “全部展开 / 全部折叠”按钮；展开状态按分组 key 记在
    ``window/expanded_groups`` 里，下次打开仍然保持。
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HistoryTree")
        self.setHeaderHidden(True)
        self.setRootIsDecorated(True)
        self.setItemsExpandable(True)
        self.setExpandsOnDoubleClick(True)
        self.setIndentation(14)
        self.setUniformRowHeights(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QTreeWidget.ScrollMode.ScrollPerPixel)
        self.setSelectionMode(QTreeWidget.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)


@dataclass(slots=True)
class TaskRun:
    """一个正在运行或已结束的任务实例，对应“搜索结果 / 复制结果”里的一个标签页。

    搜索和复制都可以同时运行多个；定时任务触发的任务同样在这里创建标签页，
    只是 ``automated`` 为 True，标签标题会带“定时”标识。
    """

    key: str
    kind: str  # "search" / "copy"
    automated: bool
    title: str
    created_at: float
    detail: str = ""
    task_id: int | None = None
    worker: object | None = None
    active: bool = True
    canceled: bool = False
    closing: bool = False
    page: QWidget | None = None
    model: ResultsTableModel | None = None
    table: ResultsTable | None = None
    summary: object | None = None
    payload: dict = field(default_factory=dict)
    plan: dict = field(default_factory=dict)

    @property
    def is_search(self) -> bool:
        return self.kind == "search"

    @property
    def state(self) -> str:
        """running / stopping / done / canceled / failed"""

        if self.canceled:
            return "canceled"
        if self.active:
            return "stopping" if self.closing else "running"
        return "failed" if self.payload.get("failed") else "done"


def result_header(
    title: str,
    *,
    automated: bool = False,
    badge_text: str = "共 0 条",
    hint: str = "",
) -> tuple[QHBoxLayout, QLabel, QLabel, QLabel]:
    """结果标签页的标题行：定时任务在这里被明确标出。"""

    row = QHBoxLayout()
    row.setSpacing(8)
    title_label = QLabel(title)
    # 任务标题（关键字）属于内容而非说明文字，用独立名字，避免被
    # “去掉说明性文字”的统一清理误伤。
    title_label.setObjectName("RunTitle")
    row.addWidget(title_label)
    if automated:
        tag = QLabel("定时任务")
        tag.setObjectName("RunTag")
        tag.setToolTip("这个任务由定时任务自动触发")
        row.addWidget(tag)
    badge = QLabel(badge_text)
    badge.setObjectName("CountBadge")
    row.addWidget(badge)
    # 提示标签始终创建（即使当前无文字），结果页直接持有它来更新状态。
    # 之前调用方用 itemAt(count-1).widget() 取提示标签，但布局末尾是
    # addStretch(1)，取到的是拉伸项（widget() 为 None），于是 run_hint
    # 属性为空，“运行中”状态永远不更新。
    hint_label = QLabel(hint)
    # 状态（运行中 / 已完成）是功能性信息，单独命名，不参与说明文字清理。
    hint_label.setObjectName("RunStatus")
    hint_label.setVisible(bool(hint))
    row.addWidget(hint_label)
    row.addStretch(1)
    return row, title_label, badge, hint_label


def configure_result_table(table: ResultsTable) -> None:
    """搜索结果表：列宽、排序与交互，新建标签页时统一调用。"""

    header = table.horizontalHeader()
    header.setMinimumSectionSize(56)
    for column, mode in (
        (0, QHeaderView.ResizeMode.Fixed),
        (1, QHeaderView.ResizeMode.Interactive),
        (2, QHeaderView.ResizeMode.Fixed),
        (3, QHeaderView.ResizeMode.Stretch),
        (4, QHeaderView.ResizeMode.Fixed),
        (5, QHeaderView.ResizeMode.Fixed),
    ):
        header.setSectionResizeMode(column, mode)
    table.setColumnWidth(0, 86)
    table.setColumnWidth(2, 64)
    table.setColumnWidth(4, 82)
    table.setColumnWidth(5, 132)
    # 结果列表：至少 400px 高、只上下滑动、文件名完整显示。
    configure_table_list(table, name_columns=(1,))
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    enable_kinetic_scrolling(table)


# 标签标题里显示的变化统计（键与 SearchSummary.counts 一致）。
TAB_COUNT_KEYS = (
    ("new", "新增"),
    ("deleted", "删除"),
    ("modified", "修改"),
)


def describe_copy_settings(
    options: CopyOptions, *, automated: bool = False
) -> tuple[str, str]:
    """复制任务的标签标题与悬浮说明。"""

    mode_text = COPY_MODE_LABELS.get(options.mode, options.mode)
    mode_short = {"mirror": "镜像", "flatten": "平铺", "overwrite": "覆盖"}.get(
        options.mode, mode_text
    )
    names = ", ".join(options.filename_filters) or "全部"
    suffixes = ", ".join(options.suffix_filters) or "全部"
    background = "定时任务自动开始" if automated else "手动开始"
    title = (
        f"{'定时 ' if automated else ''}{_shorten(names, 12)} → "
        f"{_shorten(mode_short, 6)}"
    )
    tooltip = (
        f"{'定时任务（自动触发）' if automated else '手动复制'}\n"
        f"源文件夹：{options.source}\n目标文件夹：{options.destination}\n"
        f"复制方式：{mode_text}\n文件名包含：{names}\n文件后缀：{suffixes}\n"
        f"跳过隐藏/系统文件：{'是' if options.skip_hidden else '否'}\n"
        f"开始方式：{background}"
    )
    return title, tooltip


class ResultFilterBar(QWidget):
    """搜索结果的筛选栏：原有名称 / 文件夹名 / 状态 + 类型 / 大小 / 修改时间。

    复制结果与复制记录复用同一套类型、大小类控件和样式，避免各写一套。
    """

    changed = pyqtSignal()

    KIND_ITEMS = (("all", "全部类型"), ("files", "仅文件"), ("folders", "仅文件夹"))
    SIZE_ITEMS = (
        ("any", "不限大小"),
        ("gt", "大于"),
        ("lt", "小于"),
        ("between", "介于"),
    )
    UNIT_ITEMS = ("KB", "MB", "GB")

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        show_folder: bool = True,
        show_kind: bool = True,
        compact: bool = False,
        show_hierarchy: bool = False,
        show_search: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("FilterBar")
        self._default_kind = "files" if not show_kind else "all"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.text_edit = QLineEdit()
        self.text_edit.setObjectName("FilterEdit")
        self.text_edit.setPlaceholderText(
            "筛选文件名或路径" if compact else "筛选名称或路径"
        )
        self.text_edit.setClearButtonEnabled(True)
        self.text_edit.setMinimumWidth(110)
        self.folder_edit = QLineEdit()
        self.folder_edit.setObjectName("FilterEdit")
        self.folder_edit.setPlaceholderText("按文件夹名筛选")
        self.folder_edit.setClearButtonEnabled(True)
        self.folder_edit.setMinimumWidth(104)
        self.status_combo = QComboBox()
        self.status_combo.setObjectName("FilterCombo")
        self.status_combo.setMinimumWidth(96)
        for value, label in STATUS_FILTER_ITEMS:
            self.status_combo.addItem(label, value)
        row.addWidget(self.text_edit, 1)
        if show_folder:
            row.addWidget(self.folder_edit, 1)
        else:
            self.folder_edit.setVisible(False)
        row.addWidget(self.status_combo)
        if show_search:
            self.search_combo = QComboBox()
            self.search_combo.setObjectName("FilterCombo")
            self.search_combo.setMinimumWidth(112)
            self.search_combo.setToolTip("按记录来源筛选：手动搜索或定时任务")
            for value, label in (
                ("all", "全部来源"),
                ("manual", "仅手动搜索"),
                ("schedule", "仅定时任务"),
            ):
                self.search_combo.addItem(label, value)
            row.addWidget(self.search_combo)
        if show_hierarchy:
            self.hierarchy_checkbox = QCheckBox("显示文件夹层级")
            self.hierarchy_checkbox.setToolTip(
                "开启后，所在目录按搜索目录的相对层级缩进显示，便于观察目录结构。"
            )
            row.addWidget(self.hierarchy_checkbox)
        layout.addLayout(row)

        extra = QHBoxLayout()
        extra.setSpacing(8)
        self.kind_combo = QComboBox()
        self.kind_combo.setObjectName("FilterComboLarge")
        self.kind_combo.setToolTip("只显示文件、只显示文件夹，或两者都显示")
        for value, label in self.KIND_ITEMS:
            self.kind_combo.addItem(label, value)
        if not show_kind:
            # 结果只有文件：隐藏下拉但保留取值（全部 = 不过滤）。
            self.kind_combo.setCurrentIndex(
                self.kind_combo.findData(self._default_kind)
            )
            self.kind_combo.setVisible(False)
        self.suffix_edit = QLineEdit()
        self.suffix_edit.setObjectName("FilterEdit")
        self.suffix_edit.setPlaceholderText("后缀多选，如 .txt, .jpg, .pdf；留空表示全部")
        self.suffix_edit.setClearButtonEnabled(True)
        self.suffix_edit.setMinimumWidth(130)
        self.size_mode_combo = QComboBox()
        self.size_mode_combo.setObjectName("FilterCombo")
        self.size_mode_combo.setMinimumWidth(80)
        for value, label in self.SIZE_ITEMS:
            self.size_mode_combo.addItem(label, value)
        self.size_min_spin = PageSizeSpin()
        self.size_min_spin.setToolTip("大小下限；可滚动或输入数字")
        self.size_max_spin = PageSizeSpin()
        self.size_max_spin.setToolTip("大小上限（“介于”时使用）")
        self.size_unit_combo = QComboBox()
        self.size_unit_combo.setObjectName("FilterComboSmall")
        self.size_unit_combo.addItems(self.UNIT_ITEMS)
        self.size_unit_combo.setCurrentIndex(1)
        self.size_between_label = QLabel("至")
        self.size_between_label.setObjectName("HintLabel")
        self.size_checkbox = QCheckBox("按大小筛选")
        self.size_checkbox.setToolTip("勾选后才能按文件大小过滤；留空表示不限")
        self.mtime_checkbox = QCheckBox("按修改时间筛选")
        self.mtime_checkbox.setToolTip("勾选后只显示修改时间在区间内的结果；起止可留空")
        self.mtime_from_edit = PageDateTimeEdit()
        self.mtime_from_edit.setObjectName("FilterDate")
        self.mtime_from_edit.setCalendarPopup(True)
        self.mtime_from_edit.setDisplayFormat("yyyy-MM-dd")
        self.mtime_from_edit.setTime(QTime(0, 0))
        self.mtime_to_edit = PageDateTimeEdit()
        self.mtime_to_edit.setObjectName("FilterDate")
        self.mtime_to_edit.setCalendarPopup(True)
        self.mtime_to_edit.setDisplayFormat("yyyy-MM-dd")
        self.mtime_to_edit.setTime(QTime(23, 59, 59))
        self.mtime_between_label = QLabel("至")
        self.mtime_between_label.setObjectName("HintLabel")

        if show_kind:
            extra.addWidget(self.kind_combo)
        extra.addWidget(self.suffix_edit, 1)
        layout.addLayout(extra)

        # 大小单独一行：和类型、后缀挤在一起时，弹层（约 360 像素宽）里
        # 下拉与输入框会互相压住。
        size_row = QHBoxLayout()
        size_row.setSpacing(8)
        size_row.addWidget(self.size_checkbox)
        size_row.addWidget(self.size_mode_combo)
        size_row.addWidget(self.size_min_spin)
        size_row.addWidget(self.size_between_label)
        size_row.addWidget(self.size_max_spin)
        size_row.addWidget(self.size_unit_combo)
        size_row.addStretch(1)
        layout.addLayout(size_row)

        time_row = QHBoxLayout()
        time_row.setSpacing(8)
        time_row.addWidget(self.mtime_checkbox)
        time_row.addWidget(self.mtime_from_edit)
        time_row.addWidget(self.mtime_between_label)
        time_row.addWidget(self.mtime_to_edit)
        time_row.addStretch(1)
        self.clear_button = QPushButton("清除筛选")
        self.clear_button.setObjectName("GhostButton")
        self.clear_button.clicked.connect(self.clear)
        # 放进筛选弹层时，底部已有“清除筛选”，不再重复放一个。
        self.clear_button.setVisible(False)
        time_row.addWidget(self.clear_button)
        layout.addLayout(time_row)

        self.text_edit.textChanged.connect(lambda _t: self.changed.emit())
        self.folder_edit.textChanged.connect(lambda _t: self.changed.emit())
        self.status_combo.currentIndexChanged.connect(lambda _i: self.changed.emit())
        self.kind_combo.currentIndexChanged.connect(lambda _i: self.changed.emit())
        self.suffix_edit.textChanged.connect(lambda _t: self.changed.emit())
        self.size_checkbox.toggled.connect(self._on_size_toggled)
        self.size_mode_combo.currentIndexChanged.connect(self._on_size_mode_changed)
        self.size_min_spin.valueChanged.connect(lambda _v: self.changed.emit())
        self.size_max_spin.valueChanged.connect(lambda _v: self.changed.emit())
        self.size_unit_combo.currentIndexChanged.connect(self._on_unit_changed)
        self.mtime_checkbox.toggled.connect(self._on_mtime_toggled)
        self.mtime_from_edit.dateTimeChanged.connect(lambda _d: self.changed.emit())
        self.mtime_to_edit.dateTimeChanged.connect(lambda _d: self.changed.emit())
        if show_hierarchy:
            self.hierarchy_checkbox.toggled.connect(
                lambda _c: self.changed.emit()
            )
        self._update_visibility()

    # ---- api ---------------------------------------------------------------
    def suffixes(self) -> tuple[str, ...]:
        return parse_filter_text(self.suffix_edit.text())

    def kind(self) -> str:
        return str(self.kind_combo.currentData() or self._default_kind)

    def size_mode(self) -> str:
        if not self.size_checkbox.isChecked():
            return "any"
        return str(self.size_mode_combo.currentData() or "any")

    def size_min_bytes(self) -> int:
        return self.size_min_spin.bytes_value()

    def size_max_bytes(self) -> int:
        return self.size_max_spin.bytes_value()

    def mtime_range(self) -> tuple[float, float]:
        if not self.mtime_checkbox.isChecked():
            return 0.0, 0.0
        return (
            self.mtime_from_edit.dateTime().toSecsSinceEpoch(),
            self.mtime_to_edit.dateTime().toSecsSinceEpoch(),
        )

    def hierarchy(self) -> bool:
        box = getattr(self, "hierarchy_checkbox", None)
        return bool(box is not None and box.isChecked())

    def values(self) -> dict:
        start, end = self.mtime_range()
        return {
            "search": self.search(),
            "status": str(self.status_combo.currentData() or "all"),
            "text": self.text_edit.text(),
            "folder": self.folder_edit.text(),
            "kind": self.kind(),
            "suffixes": self.suffixes(),
            "size_mode": self.size_mode(),
            "size_min": self.size_min_bytes(),
            "size_max": self.size_max_bytes(),
            "mtime_from": start,
            "mtime_to": end,
        }

    def search(self) -> str:
        combo = getattr(self, "search_combo", None)
        if combo is None:
            return "all"
        return str(combo.currentData() or "all")

    def is_active(self) -> bool:
        values = self.values()
        return bool(
            values["search"] != "all"
            or values["text"].strip()
            or values["folder"].strip()
            or values["status"] != "all"
            or values["kind"] != self._default_kind
            or values["suffixes"]
            or values["size_mode"] != "any"
            or values["mtime_from"]
            or values["mtime_to"]
        )

    def apply_to(self, model: ResultsTableModel) -> None:
        """把当前筛选值套到某个结果表上（每个任务标签页各有一份模型）。"""

        values = self.values()
        model.set_filters(
            values["status"],
            values["text"],
            values["folder"],
            kind_filter=values["kind"],
            suffixes=values["suffixes"],
            size_mode=values["size_mode"],
            size_min=values["size_min"],
            size_max=values["size_max"],
            mtime_from=values["mtime_from"],
            mtime_to=values["mtime_to"],
        )

    def clear(self) -> None:
        widgets = (
            self.text_edit,
            self.folder_edit,
            self.status_combo,
            self.kind_combo,
            self.suffix_edit,
            self.size_checkbox,
            self.size_mode_combo,
            self.mtime_checkbox,
        )
        for widget in widgets:
            widget.blockSignals(True)
        try:
            self.text_edit.clear()
            self.folder_edit.clear()
            self.status_combo.setCurrentIndex(0)
            self.kind_combo.setCurrentIndex(
                self.kind_combo.findData(self._default_kind)
            )
            self.suffix_edit.clear()
            self.size_checkbox.setChecked(False)
            self.size_mode_combo.setCurrentIndex(0)
            self.size_min_spin.setValue(0)
            self.size_max_spin.setValue(0)
            self.mtime_checkbox.setChecked(False)
        finally:
            for widget in widgets:
                widget.blockSignals(False)
        self._update_visibility()
        self.changed.emit()

    # ---- internals ----------------------------------------------------------
    def _on_size_toggled(self, _checked: bool) -> None:
        self._update_visibility()
        self.changed.emit()

    def _on_size_mode_changed(self, _index: int) -> None:
        self._update_visibility()
        self.changed.emit()

    def _on_mtime_toggled(self, _checked: bool) -> None:
        self._update_visibility()
        self.changed.emit()

    def _on_unit_changed(self, index: int) -> None:
        label = self.UNIT_ITEMS[max(0, min(len(self.UNIT_ITEMS) - 1, index))]
        self.size_min_spin.set_unit(label)
        self.size_max_spin.set_unit(label)
        self.changed.emit()

    def _update_visibility(self) -> None:
        size_on = self.size_checkbox.isChecked()
        mode = self.size_mode()
        self.size_mode_combo.setEnabled(size_on)
        self.size_unit_combo.setEnabled(size_on)
        self.size_min_spin.setVisible(size_on)
        self.size_between_label.setVisible(size_on and mode == "between")
        self.size_max_spin.setVisible(size_on and mode == "between")
        time_on = self.mtime_checkbox.isChecked()
        self.mtime_from_edit.setVisible(time_on)
        self.mtime_to_edit.setVisible(time_on)
        self.mtime_between_label.setVisible(time_on)


class ChevronComboBox(QComboBox):
    """右侧带选择图标的下拉框。

    样式表给 ``QComboBox::drop-down`` 定了宽度却没有给 ``::down-arrow``
    指定图片，Windows 下自带的箭头就不再绘制，选择框右边看起来是空的。
    这里在控件右侧自绘一个箭头，保证“点这里可以选择”这件事看得见。
    """

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(QColor("#64748B"), 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        center_x = self.width() - 13
        center_y = self.height() // 2
        painter.drawLine(
            QPoint(center_x - 4, center_y - 2), QPoint(center_x, center_y + 2)
        )
        painter.drawLine(
            QPoint(center_x, center_y + 2), QPoint(center_x + 4, center_y - 2)
        )
        painter.end()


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

        self.combo = ChevronComboBox()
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


def _virtual_screen_union() -> QRect:
    """所有显示器的合并桌面范围（没有屏幕时给一个默认值）。"""

    area: QRect | None = None
    for screen in QApplication.screens():
        geometry = screen.availableGeometry()
        area = geometry if area is None else area.united(geometry)
    return area if area is not None else QRect(0, 0, 1920, 1080)


class WindowRectWidget(QWidget):
    """按真实比例画出窗口矩形和屏幕关系的预览图。

    - 虚线框：显示器可用区域；蓝框：窗口当前大小和位置。
    - 绿色区域：窗口正好落在屏幕上，完全可见。
    - 溢出部分画成红色，一眼就能看出窗口是否会超出屏幕。
    """

    MAX_PIXEL_WIDTH = 240
    MAX_PIXEL_HEIGHT = 130

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("RectPreview")
        self.setMinimumHeight(200)
        self._screen = QRect(0, 0, 1920, 1080)
        self._rect = QRect(0, 0, 1280, 820)
        self._label = ""
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_geometry_preview(
        self, screen: QRect, rect: QRect, label: str = ""
    ) -> None:
        self._screen = QRect(screen) if screen.isValid() else QRect(0, 0, 1920, 1080)
        self._rect = QRect(rect)
        self._label = label
        self.setToolTip(
            f"{label}\n窗口：{rect.width()} × {rect.height()}，"
            f"位置 ({rect.x()}, {rect.y()})"
            if label
            else f"窗口：{rect.width()} × {rect.height()}"
        )
        self.update()

    def rect(self) -> QRect:
        return QRect(self._rect)

    def screen_rect(self) -> QRect:
        return QRect(self._screen)

    def _mapping(self) -> tuple[float, QPointF]:
        """屏幕范围 → 控件坐标的缩放与偏移（等比缩放并居中）。"""

        width = max(1, self.width())
        height = max(1, self.height())
        margin = 8
        screen = self._screen
        scale = min(
            (width - margin * 2) / max(1, screen.width()),
            (height - margin * 2) / max(1, screen.height()),
        )
        offset_x = margin + (width - margin * 2 - screen.width() * scale) / 2
        offset_y = margin + (height - margin * 2 - screen.height() * scale) / 2
        return scale, QPointF(
            offset_x - screen.x() * scale, offset_y - screen.y() * scale
        )

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt API name)
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#F8FAFC"))
        scale, offset = self._mapping()
        screen = self._screen
        screen_rect = QRectF(
            offset.x() + screen.x() * scale,
            offset.y() + screen.y() * scale,
            screen.width() * scale,
            screen.height() * scale,
        )
        window_rect = QRectF(
            offset.x() + self._rect.x() * scale,
            offset.y() + self._rect.y() * scale,
            max(2.0, self._rect.width() * scale),
            max(2.0, self._rect.height() * scale),
        )
        painter.fillRect(screen_rect, QColor("#FFFFFF"))
        pen = QPen(QColor("#CBD5E1"), 1, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawRect(screen_rect)

        visible = window_rect.intersected(screen_rect)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#3B82F6"))
        painter.drawRoundedRect(window_rect, 2, 2)
        if visible.width() > 0 and visible.height() > 0:
            painter.setBrush(QColor("#22C55E"))
            painter.drawRoundedRect(visible, 2, 2)
        if not window_rect.contains(screen_rect) and not screen_rect.contains(
            window_rect
        ):
            painter.setBrush(QColor("#EF4444"))
            painter.drawRoundedRect(window_rect, 2, 2)

        painter.setPen(QColor("#334155"))
        font = painter.font()
        font.setPointSize(max(8, font.pointSize() - 1))
        painter.setFont(font)
        caption = (
            f"屏幕 {screen.width()} × {screen.height()}  ·  "
            f"窗口 {self._rect.width()} × {self._rect.height()}"
        )
        painter.drawText(
            self.rect().adjusted(8, 4, -8, 0),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
            caption,
        )
        painter.end()


class WindowSizeDialog(QDialog):
    """设置窗口最小尺寸，以及下一次显示的大小和位置（带预览）。"""

    SNAP = 8

    def __init__(
        self,
        window: "MainWindow",
        *,
        minimum: tuple[int, int],
        rect: tuple[int, int, int, int],
        maximized: bool = False,
    ) -> None:
        super().__init__(window)
        self.window_ref = window
        self.setWindowTitle("窗口大小与位置")
        self.setModal(True)
        self.resize(640, 700)
        self.setMinimumWidth(600)
        self._suppress = False

        available = window.screen().availableGeometry() if window.screen() else None
        self._available = (
            available if available is not None else QApplication.primaryScreen().availableGeometry()
        )
        self._screen_union = _virtual_screen_union()
        self._maximized = bool(maximized)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 14, 18, 12)
        outer.setSpacing(10)

        intro = QLabel(
            "下面的值在下次启动时使用。预览图按真实比例画出屏幕和窗口："
            "绿色表示窗口完整可见，红色表示会超出屏幕。"
        )
        intro.setObjectName("HintLabel")
        intro.setWordWrap(True)
        outer.addWidget(intro)

        self.preview = WindowRectWidget()
        outer.addWidget(self.preview, 1)

        # 最小窗口大小 -----------------------------------------------------
        min_box = QGroupBox("最小窗口大小")
        min_form = QFormLayout(min_box)
        min_form.setContentsMargins(12, 10, 12, 10)
        min_form.setSpacing(8)
        min_row = QHBoxLayout()
        min_row.setSpacing(6)
        self.min_width_spin = QSpinBox()
        self.min_width_spin.setRange(320, 7680)
        self.min_width_spin.setSuffix(" px")
        self.min_width_spin.setValue(int(minimum[0]))
        self.min_height_spin = QSpinBox()
        self.min_height_spin.setRange(240, 4320)
        self.min_height_spin.setSuffix(" px")
        self.min_height_spin.setValue(int(minimum[1]))
        min_row.addWidget(QLabel("宽"))
        min_row.addWidget(self.min_width_spin)
        min_row.addSpacing(8)
        min_row.addWidget(QLabel("高"))
        min_row.addWidget(self.min_height_spin)
        min_row.addStretch(1)
        min_form.addRow("最小尺寸", self._wrap(min_row))
        min_hint = QLabel("窗口不能被拖得比这里更小；默认 760 × 440。")
        min_hint.setObjectName("HintLabel")
        min_hint.setWordWrap(True)
        min_form.addRow(min_hint)
        outer.addWidget(min_box)

        # 下一次显示的大小与位置 -------------------------------------------
        next_box = QGroupBox("下一次显示的大小和位置")
        next_form = QFormLayout(next_box)
        next_form.setContentsMargins(12, 10, 12, 10)
        next_form.setSpacing(8)
        size_row = QHBoxLayout()
        size_row.setSpacing(6)
        self.width_spin = QSpinBox()
        self.width_spin.setRange(200, 7680)
        self.width_spin.setSuffix(" px")
        self.width_spin.setValue(int(rect[2]))
        self.height_spin = QSpinBox()
        self.height_spin.setRange(150, 4320)
        self.height_spin.setSuffix(" px")
        self.height_spin.setValue(int(rect[3]))
        size_row.addWidget(QLabel("宽"))
        size_row.addWidget(self.width_spin)
        size_row.addSpacing(8)
        size_row.addWidget(QLabel("高"))
        size_row.addWidget(self.height_spin)
        size_row.addStretch(1)
        next_form.addRow("窗口大小", self._wrap(size_row))

        pos_row = QHBoxLayout()
        pos_row.setSpacing(6)
        self.x_spin = QSpinBox()
        self.x_spin.setRange(-32768, 32768)
        self.x_spin.setValue(int(rect[0]))
        self.y_spin = QSpinBox()
        self.y_spin.setRange(-32768, 32768)
        self.y_spin.setValue(int(rect[1]))
        pos_row.addWidget(QLabel("X"))
        pos_row.addWidget(self.x_spin)
        pos_row.addSpacing(8)
        pos_row.addWidget(QLabel("Y"))
        pos_row.addWidget(self.y_spin)
        pos_row.addStretch(1)
        next_form.addRow("窗口位置", self._wrap(pos_row))

        button_row = QHBoxLayout()
        button_row.setSpacing(6)
        self.use_current_button = QPushButton("用当前窗口")
        self.use_current_button.setToolTip("把现在窗口的大小和位置填进来")
        self.use_current_button.clicked.connect(self._use_current)
        self.center_button = QPushButton("居中")
        self.center_button.setToolTip("将窗口放到主屏幕正中")
        self.center_button.clicked.connect(self._center)
        self.fit_button = QPushButton("适应屏幕")
        self.fit_button.setToolTip("缩到屏幕可用区域大小并居中")
        self.fit_button.clicked.connect(self._fit_screen)
        for button in (
            self.use_current_button,
            self.center_button,
            self.fit_button,
        ):
            button_row.addWidget(button)
        button_row.addStretch(1)
        next_form.addRow("快捷", self._wrap(button_row))

        self.maximized_checkbox = QCheckBox("下次启动时最大化显示")
        self.maximized_checkbox.setChecked(self._maximized)
        next_form.addRow(self.maximized_checkbox)

        self.warning_label = QLabel("")
        self.warning_label.setObjectName("HintLabel")
        self.warning_label.setWordWrap(True)
        next_form.addRow(self.warning_label)
        outer.addWidget(next_box)

        footer = QDialogButtonBox()
        reset_button = footer.addButton(
            "恢复默认", QDialogButtonBox.ButtonRole.ResetRole
        )
        reset_button.clicked.connect(self._reset_defaults)
        apply_button = footer.addButton("应用到当前窗口", QDialogButtonBox.ButtonRole.ActionRole)
        apply_button.setToolTip("保存设置，并把窗口立即变成这里的大小和位置")
        apply_button.clicked.connect(self._apply_now)
        footer.addButton("保存", QDialogButtonBox.ButtonRole.AcceptRole)
        footer.addButton("取消", QDialogButtonBox.ButtonRole.RejectRole)
        footer.accepted.connect(self.accept)
        footer.rejected.connect(self.reject)
        outer.addWidget(footer)

        for spin in (
            self.min_width_spin,
            self.min_height_spin,
            self.width_spin,
            self.height_spin,
            self.x_spin,
            self.y_spin,
        ):
            spin.valueChanged.connect(self._on_values_changed)
        self.maximized_checkbox.toggled.connect(self._on_values_changed)
        self._refresh_preview()

    @staticmethod
    def _wrap(layout) -> QWidget:
        holder = QWidget()
        holder.setLayout(layout)
        layout.setContentsMargins(0, 0, 0, 0)
        return holder

    # ---- values --------------------------------------------------------------
    def minimum_size(self) -> tuple[int, int]:
        return (self.min_width_spin.value(), self.min_height_spin.value())

    def window_rect(self) -> tuple[int, int, int, int]:
        return (
            self.x_spin.value(),
            self.y_spin.value(),
            self.width_spin.value(),
            self.height_spin.value(),
        )

    def maximized(self) -> bool:
        return self.maximized_checkbox.isChecked()

    # ---- preview -------------------------------------------------------------
    def _on_values_changed(self, *_args) -> None:
        if self._suppress:
            return
        # 窗口不能小于最小尺寸：改最小尺寸时同步放大当前值。
        minimum = self.minimum_size()
        self._suppress = True
        try:
            if self.width_spin.value() < minimum[0]:
                self.width_spin.setValue(minimum[0])
            if self.height_spin.value() < minimum[1]:
                self.height_spin.setValue(minimum[1])
        finally:
            self._suppress = False
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        rect = QRect(*self.window_rect())
        screen = self._screen_union
        self.preview.set_geometry_preview(
            screen, rect, "本次设置的窗口（虚线为屏幕范围）"
        )
        problems: list[str] = []
        available = self._available
        if self.maximized():
            problems.append("下次启动会直接最大化。")
        else:
            if rect.width() > available.width() or rect.height() > available.height():
                problems.append(
                    f"窗口比屏幕可用区域（{available.width()} × {available.height()}）大，"
                    "启动时会被自动缩小。"
                )
            if (
                rect.x() > available.right()
                or rect.y() > available.bottom()
                or rect.x() + rect.width() <= available.left()
                or rect.y() + rect.height() <= available.top()
            ):
                problems.append("窗口完全在屏幕之外，启动时会被拉回屏幕内。")
        minimum = self.minimum_size()
        if minimum[0] > available.width() or minimum[1] > available.height():
            problems.append("最小尺寸比屏幕还大，窗口可能显示不全。")
        self.warning_label.setText("\n".join(problems))

    def _use_current(self) -> None:
        x, y, width, height = self.window_ref.normal_window_rect()
        self._suppress = True
        try:
            self.width_spin.setValue(int(width))
            self.height_spin.setValue(int(height))
            self.x_spin.setValue(int(x))
            self.y_spin.setValue(int(y))
            self.maximized_checkbox.setChecked(self.window_ref.isMaximized())
        finally:
            self._suppress = False
        self._refresh_preview()

    def _center(self) -> None:
        rect = self.window_rect()
        x = self._available.left() + (self._available.width() - rect[2]) // 2
        y = self._available.top() + (self._available.height() - rect[3]) // 2
        self._suppress = True
        try:
            # 窗口比屏幕还大时居中会得到负坐标，靠左/上对齐即可。
            self.x_spin.setValue(max(self._available.left(), x))
            self.y_spin.setValue(max(self._available.top(), y))
            self.maximized_checkbox.setChecked(False)
        finally:
            self._suppress = False
        self._refresh_preview()

    def _fit_screen(self) -> None:
        rect = self.window_rect()
        width = min(rect[2], self._available.width())
        height = min(rect[3], self._available.height())
        self._suppress = True
        try:
            self.width_spin.setValue(width)
            self.height_spin.setValue(height)
        finally:
            self._suppress = False
        self._center()

    def _reset_defaults(self) -> None:
        available = self._available
        width = max(760, min(1280, available.width() - 30))
        height = max(440, min(820, available.height() - 30))
        self._suppress = True
        try:
            self.min_width_spin.setValue(760)
            self.min_height_spin.setValue(440)
            self.width_spin.setValue(width)
            self.height_spin.setValue(height)
            self.x_spin.setValue(available.left() + (available.width() - width) // 2)
            self.y_spin.setValue(available.top() + (available.height() - height) // 2)
            self.maximized_checkbox.setChecked(False)
        finally:
            self._suppress = False
        self._refresh_preview()

    def _apply_now(self) -> None:
        self.window_ref.apply_window_layout(
            minimum_size=self.minimum_size(),
            rect=self.window_rect(),
            maximized=self.maximized(),
            persist=True,
            resize_now=True,
        )
        self._use_current()
        self.accept()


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
            "1. 选择搜索目录，输入一个或多个关键词；多个关键词用 | 分隔。",
            "2. 在“搜索范围”中选择只搜文件、只搜文件夹，或两者都搜。",
            "3. 结果中的“新增 / 删除 / 修改”表示与上次快照的差异。",
            "4. 双击结果可打开文件或文件夹；右键可复制路径、收藏。",
            "5. 可以同时进行多个搜索：每个任务在“搜索结果”里单独占一个标签页，"
            "关闭标签页即停止该任务；定时任务触发的任务同样出现在这里并带“定时任务”标识。",
            "6. 各页筛选条件都收在“筛选”按钮里，点开面板（向左张开）即可按状态、"
            "后缀、大小、时间等组合过滤。",
            "7. 在“搜索记录”中选中分组后，可点“设为定时任务”；也可在“定时任务”页新建任务。",
            "8. 定时任务支持多个关键词、执行间隔和首次开始时间，只与关联或最新匹配记录对比；"
            "多个定时任务可以同时执行。同一个定时任务每次运行都刷新在它原来那个结果标签页里，"
            "不会越开越多；每次运行都会记入“定时任务记录”。",
            "9. 在“定时任务”页底部可以添加多个免打扰时段，期间任务照常执行但不弹提醒。",
            "10. 在“文件复制”页可以同时运行多个复制任务，每个任务在“复制结果”里单独占一个标签页，"
            "可暂停、继续或关闭标签页停止；每个任务页有三段进度——扫描源文件夹、整体复制、"
            "以及按字节刷新的“单个文件”进度（同时显示当前文件名与已复制字节）。"
            "窗口变窄时先压缩文字，进度条始终保持完整高度。",
            "11. 在“收藏夹”标签页可以新建分类、重命名、移动或移除收藏；"
            "“收藏夹分类”和“搜索分组”左栏各有一个“收起 / 展开分类”按钮，"
            "收起后只留一条窄条；没有“全部展开 / 全部折叠”按钮。",
            "12. 点击分组左侧箭头可以展开该组的每次运行，展开状态会记住；"
            "双击某次运行加载当时的快照，双击分组加载最近一次。",
            "13. 窗口的位置、大小和最大化状态会自动保存，下次启动按上次的样子打开；"
            "也可在“文件 → 窗口大小与位置”里设置最小窗口大小和下一次显示的大小、"
            "位置，设置页带按比例的预览图。",
            "14. 所有标签页的所有控件都可以上下移动：卡片、标签、按钮上滚轮也滚页面，"
            "窗口变矮时页面出现滚动条。所有列表 / 表格至少 400 像素高，"
            "指针在列表上时只滚列表本身（不会带着页面一起动），列表只上下滑动。",
            "15. 列表里的文件名一律完整显示：名称列按最长内容自动加宽、不显示省略号，"
            "放不下时用底部的横向滚动条；任务标签页的标题也完整显示，"
            "挤不下时用标签栏两侧的左右滚动按钮。标签页右侧的“叉”是唯一的关闭按钮，"
            "没有任务时标签栏会整个收起，只显示一行提示。",
            "16. 快捷键：Ctrl+F 关键词，Ctrl+L 目录，F5 搜索，Esc 停止当前任务，"
            "Ctrl+W 窗口大小与位置。",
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
            "相同的搜索目录和关键字会归到同一个“搜索分组”，"
            "点分组左侧箭头可展开每次运行，右侧也会列出该组的所有运行。",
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
            "搜索记录页仍会按目录和关键词把多次运行收进同一个分组，界面不会变得杂乱。"
            "选中分组后可直接“设为定时任务”，任务可再设置多个关键词和首次执行时间。"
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

        window_row = QHBoxLayout()
        window_row.setSpacing(8)
        window_row.addWidget(
            QLabel("最小窗口大小、下一次显示的大小与位置（带预览）：")
        )
        window_row.addStretch(1)
        window_button = QPushButton("窗口大小与位置")
        window_button.setToolTip("打开窗口布局设置，可在预览里调整")
        window_button.clicked.connect(self.window_ref.open_window_size_dialog)
        window_row.addWidget(window_button)
        layout.addLayout(window_row)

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
            "托盘图标单击或双击可重新打开窗口。关闭到托盘后程序仍会继续执行定时任务；"
            "每个任务按自己的间隔和开始时间检查变化，多个任务可以同时运行，"
            "并通过 Windows 通知提醒。免打扰时段内只记录结果，不弹通知。"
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
            "搜索关键词支持多个：包含/通配符模式用 | 或换行分隔，正则模式每行一个表达式。",
            "搜索记录按“目录 + 关键词”自动分组，点分组左侧的箭头可以展开每次运行。",
            "在“定时任务”页可以新建任务，设置多个关键词、执行间隔和首次开始时间。",
            "定时任务优先与关联历史对比；未关联或记录已删除时，自动与最新匹配记录对比。",
            "在“搜索设置”页添加多个免打扰时段；跨夜时段如 22:00 - 08:00 可直接填写。",
            "免打扰时段只关闭提醒，定时任务仍会执行并把变化写入“定时任务记录”。",
            "“文件复制”页支持四种方式：完整结构、合并到同一层、增量差异和覆盖复制。",
            "复制任务在“定时任务 → 复制任务”中创建，也可以从“文件复制”页一键添加。",
            "复制完成后，“复制结果”显示每个文件的结果，“复制记录”保留每次执行的统计。",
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
            "本地检索 · 变更追踪 · 文件夹搜索 · 定时任务 · 文件复制 · 收藏夹\n"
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
        open_issues = QPushButton("反馈问题")
        open_issues.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(GITHUB_ISSUES_URL))
        )
        buttons.addWidget(open_data)
        buttons.addWidget(open_favorites)
        buttons.addWidget(open_github)
        buttons.addWidget(open_issues)
        buttons.addStretch(1)
        layout.addLayout(buttons)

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


class ScheduledTaskDialog(QDialog):
    """Create or edit one scheduled task.

    Unlike the earlier flow, a task no longer has to be cloned from a history
    record: the directory, several keywords, matching mode, interval and first
    start time can all be set here.
    """

    def __init__(
        self,
        parent: QWidget,
        *,
        task: ScheduledTaskRecord | None = None,
        record: SearchRecordSummary | None = None,
        initial: SearchOptions | None = None,
        template: HistoryTemplateRecord | None = None,
        link_template: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑定时任务" if task is not None else "新建定时任务")
        self.setModal(True)
        self.setMinimumWidth(640)
        self._task = task
        self._record = record
        self._template = template
        self._source_search_id = (
            task.source_search_id
            if task is not None
            else (
                record.id
                if record is not None
                else (
                    template.source_id
                    if template is not None and link_template
                    else None
                )
            )
        )
        self._task_type = (
            task.task_type
            if task is not None
            else (template.task_type if template is not None else "search")
        )
        self._options_snapshot = (
            task.options_snapshot if task is not None else ""
        )
        self._template_fingerprint = (
            task.template_fingerprint if task is not None else ""
        )
        self._link_template = link_template
        self._options: SearchOptions | None = None
        self._interval_minutes = 30
        self._start_at = ""
        self._enabled = True

        options = (
            task.options()
            if task is not None
            else (
                template.search_options()
                if template is not None
                else (
                    SearchOptions(
                        root=record.root,
                        term=record.query,
                        match_mode=record.match_mode,
                        case_sensitive=record.case_sensitive,
                        include_hidden=record.include_hidden,
                        include_folders=record.include_folders,
                        folders_only=record.folders_only,
                    )
                    if record is not None
                    else initial
                )
            )
        )
        if options is None:
            options = SearchOptions(root="", term="")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        intro = QLabel(
            "关键词可以填多个：包含/通配符模式用 | 或换行分隔，正则模式每行一个表达式。"
            "任务到点后会静默搜索并记录结果。"
        )
        intro.setObjectName("HintLabel")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        root_row = QHBoxLayout()
        root_row.setSpacing(6)
        self.root_edit = QLineEdit(options.root)
        self.root_edit.setPlaceholderText("选择或输入搜索目录")
        self.browse_button = QPushButton("选择目录")
        self.browse_button.clicked.connect(self._choose_directory)
        root_row.addWidget(self.root_edit, 1)
        root_row.addWidget(self.browse_button)
        form.addRow("搜索目录", root_row)

        self.keywords_edit = QPlainTextEdit(options.term)
        self.keywords_edit.setPlaceholderText(
            "多个关键词：每行一个，或用 | 分隔\n例如：\n*.jpg | *.png\n报告"
        )
        self.keywords_edit.setFixedHeight(86)
        form.addRow("搜索关键词", self.keywords_edit)

        self.mode_combo = QComboBox()
        for mode_value, label in MODE_ITEMS:
            self.mode_combo.addItem(label, mode_value)
        mode_index = self.mode_combo.findData(options.match_mode)
        self.mode_combo.setCurrentIndex(max(0, mode_index))
        form.addRow("匹配方式", self.mode_combo)

        self.target_combo = QComboBox()
        for value, label in TARGET_ITEMS:
            self.target_combo.addItem(label, value)
        if options.folders_only:
            target = "folders"
        elif options.include_folders:
            target = "all"
        else:
            target = "files"
        self.target_combo.setCurrentIndex(max(0, self.target_combo.findData(target)))
        form.addRow("搜索范围", self.target_combo)

        option_row = QHBoxLayout()
        option_row.setSpacing(14)
        self.case_checkbox = QCheckBox("区分大小写")
        self.case_checkbox.setChecked(options.case_sensitive)
        self.hidden_checkbox = QCheckBox("包含隐藏/系统")
        self.hidden_checkbox.setChecked(options.include_hidden)
        option_row.addWidget(self.case_checkbox)
        option_row.addWidget(self.hidden_checkbox)
        option_row.addStretch(1)
        form.addRow("选项", option_row)

        interval_row = QHBoxLayout()
        interval_row.setSpacing(6)
        self.interval_spin = PageSpinBox()
        self.interval_spin.setRange(1, 720)
        self.interval_spin.setSingleStep(5)
        self.interval_spin.setValue(
            task.interval_minutes if task is not None else 30
        )
        self.interval_spin.setSuffix(" 分钟")
        interval_row.addWidget(self.interval_spin)
        interval_row.addWidget(QLabel("执行一次；任务之间互不影响"))
        interval_row.addStretch(1)
        form.addRow("执行间隔", interval_row)

        start_row = QHBoxLayout()
        start_row.setSpacing(6)
        self.start_checkbox = QCheckBox("指定开始执行时间")
        self.start_edit = PageDateTimeEdit()
        self.start_edit.setCalendarPopup(True)
        self.start_edit.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.start_edit.setDateTime(QDateTime.currentDateTime().addSecs(60))
        self.start_edit.setEnabled(False)
        self.start_checkbox.toggled.connect(self.start_edit.setEnabled)
        start_row.addWidget(self.start_checkbox)
        start_row.addWidget(self.start_edit)
        start_row.addWidget(QLabel("（不勾选则立即开始）"))
        start_row.addStretch(1)
        form.addRow("开始执行", start_row)
        if task is not None and task.start_at:
            try:
                parsed = datetime.fromisoformat(task.start_at)
                if parsed.tzinfo is not None:
                    parsed = parsed.astimezone().replace(tzinfo=None)
                self.start_edit.setDateTime(QDateTime(parsed))
            except (TypeError, ValueError):
                pass
            self.start_checkbox.setChecked(True)

        self.enabled_checkbox = QCheckBox("创建后启用")
        self.enabled_checkbox.setChecked(task.enabled if task is not None else True)
        form.addRow("状态", self.enabled_checkbox)
        layout.addLayout(form)

        source_text = (
            f"界面关联历史记录 #{self._source_search_id}（弱引用）；"
            "记录被删除后任务仍按参数指纹与最新匹配记录对比，不会失效。"
            if self._source_search_id is not None
            else "未关联固定历史记录：首次执行创建快照，以后与最新匹配记录对比。"
        )
        source_label = QLabel(source_text)
        source_label.setObjectName("HintLabel")
        source_label.setWordWrap(True)
        layout.addWidget(source_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _choose_directory(self) -> None:
        start = self.root_edit.text().strip() or os.path.expanduser("~")
        chosen = QFileDialog.getExistingDirectory(self, "选择搜索目录", start)
        if chosen:
            self.root_edit.setText(chosen)

    def accept(self) -> None:
        root = normalize_root_path(self.root_edit.text())
        if not root or not os.path.isdir(root):
            QMessageBox.warning(
                self, "无法保存任务", "请选择一个存在且可访问的搜索目录。"
            )
            return
        keywords = self.keywords_edit.toPlainText().strip()
        if not keywords:
            QMessageBox.warning(self, "无法保存任务", "请至少填写一个搜索关键词。")
            return
        target = self.target_combo.currentData() or "files"
        options = SearchOptions(
            root=root,
            term=keywords,
            match_mode=self.mode_combo.currentData() or "contains",
            case_sensitive=self.case_checkbox.isChecked(),
            include_hidden=self.hidden_checkbox.isChecked(),
            include_folders=target != "files",
            folders_only=target == "folders",
        )
        try:
            QueryMatcher(options)
        except SearchError as exc:
            QMessageBox.warning(self, "无法保存任务", str(exc))
            return

        start_at = ""
        if self.start_checkbox.isChecked():
            moment = self.start_edit.dateTime().toPyDateTime()
            if moment.tzinfo is None:
                moment = moment.astimezone()
            start_at = moment.isoformat(timespec="seconds")

        self._options = options
        self._interval_minutes = self.interval_spin.value()
        self._start_at = start_at
        self._enabled = self.enabled_checkbox.isChecked()
        # 参数快照 + 指纹是任务的真实身份；source_search_id 只是界面弱引用。
        self._template_fingerprint = search_template_fingerprint(options)
        self._options_snapshot = json.dumps(
            {
                "kind": "search",
                "root": options.root,
                "term": options.term,
                "match_mode": options.match_mode,
                "case_sensitive": options.case_sensitive,
                "include_hidden": options.include_hidden,
                "include_folders": options.include_folders,
                "folders_only": options.folders_only,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        super().accept()

    def values(self) -> dict:
        if self._options is None:
            raise RuntimeError("Task dialog was not accepted.")
        return {
            "options": self._options,
            "interval_minutes": self._interval_minutes,
            "start_at": self._start_at,
            "enabled": self._enabled,
            "source_search_id": self._source_search_id,
            "task_type": getattr(self, "_task_type", "search"),
            "options_snapshot": getattr(self, "_options_snapshot", ""),
            "template_fingerprint": getattr(self, "_template_fingerprint", ""),
        }


class HistoryTemplateDialog(QDialog):
    """从搜索历史/复制历史挑一条作为模板（骨架）。

    只返回参数快照与指纹；``source_id`` 仅用于界面回显，
    运行时由 ``HistoryDatabase.resolve_task_baseline`` 按指纹重解析。
    """

    def __init__(
        self,
        parent: QWidget,
        database: HistoryDatabase,
        *,
        task_type: str = "search",
        initial_keyword: str = "",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("选择历史模板")
        self.setModal(True)
        self.setMinimumSize(760, 460)
        self._database = database
        self._templates: list[HistoryTemplateRecord] = []
        self._chosen: HistoryTemplateRecord | None = None
        self._link_source = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(8)

        top = QHBoxLayout()
        self.type_combo = QComboBox()
        self.type_combo.addItem("搜索任务模板", "search")
        self.type_combo.addItem("复制任务模板", "copy")
        index = self.type_combo.findData(task_type)
        if index >= 0:
            self.type_combo.setCurrentIndex(index)
        self.type_combo.currentIndexChanged.connect(self.reload)
        self.search_edit = QLineEdit(initial_keyword)
        self.search_edit.setPlaceholderText("按目录或关键词筛选模板")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self.reload)
        top.addWidget(self.type_combo)
        top.addWidget(self.search_edit, 1)
        layout.addLayout(top)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.template_list = QListWidget()
        self.template_list.setObjectName("HistoryList")
        self.template_list.setVerticalScrollMode(
            QListWidget.ScrollMode.ScrollPerPixel
        )
        self.template_list.currentRowChanged.connect(self._show_preview)
        self.template_list.itemDoubleClicked.connect(lambda _i: self.accept())
        configure_list_widget(self.template_list)
        enable_kinetic_scrolling(self.template_list)
        self.preview_label = QLabel("请选择左侧模板")
        self.preview_label.setObjectName("HintLabel")
        self.preview_label.setWordWrap(True)
        self.preview_label.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
        )
        splitter.addWidget(self.template_list)
        splitter.addWidget(self.preview_label)
        splitter.setSizes([340, 380])
        layout.addWidget(splitter, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        self.fill_only_button = QPushButton("只填参数")
        self.link_button = QPushButton("填参数并关联最新记录")
        self.link_button.setObjectName("PrimaryButton")
        buttons.addButton(
            self.fill_only_button, QDialogButtonBox.ButtonRole.ActionRole
        )
        buttons.addButton(self.link_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.fill_only_button.clicked.connect(lambda: self._finish(False))
        self.link_button.clicked.connect(lambda: self._finish(True))
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(lambda: self._finish(True))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.reload()

    # ------------------------------------------------------------------ api ---
    def task_type(self) -> str:
        return str(self.type_combo.currentData() or "search")

    def chosen(self) -> HistoryTemplateRecord | None:
        return self._chosen

    def link_source(self) -> bool:
        return self._link_source

    def reload(self) -> None:
        self.template_list.clear()
        try:
            self._templates = self._database.list_history_templates(
                self.task_type(), self.search_edit.text().strip(), limit=300
            )
        except Exception as exc:  # noqa: BLE001 - 骨架里只做提示
            self._templates = []
            self.preview_label.setText(f"读取历史模板失败：{exc}")
        for template in self._templates:
            item = QListWidgetItem(f"{template.title}    ·    {template.last_at[:16]}")
            item.setToolTip(f"{template.root}\n{template.term}")
            self.template_list.addItem(item)
        if self._templates:
            self.template_list.setCurrentRow(0)
        else:
            self.preview_label.setText("没有匹配的历史记录。")

    def _show_preview(self, row: int) -> None:
        if not (0 <= row < len(self._templates)):
            self.preview_label.setText("请选择左侧模板")
            return
        template = self._templates[row]
        self.preview_label.setText(
            f"类型：{template.task_type}\n"
            f"目录：{template.root}\n"
            f"关键词/目标：{template.term}\n"
            f"匹配方式：{template.match_mode}\n"
            f"最近使用：{template.last_at}\n\n"
            f"指纹：{template.fingerprint}\n\n"
            "只填参数：任务会保留自己的参数快照，不与任何历史记录绑定。\n"
            "填参数并关联：同时把最新记录设为界面上的弱引用；"
            "记录被删除后任务仍按指纹找到最新匹配，不会失效。"
        )

    def _finish(self, link: bool) -> None:
        row = self.template_list.currentRow()
        if not (0 <= row < len(self._templates)):
            self._chosen = None
            self.reject()
            return
        self._chosen = self._templates[row]
        self._link_source = link
        self.accept()


class CopyTaskDialog(QDialog):
    """Create or edit one scheduled copy task.

    Copy tasks are managed from the "定时任务" tab now; the "文件复制" tab is
    only the place where a copy is configured and started right away.
    """

    def __init__(
        self,
        parent: QWidget,
        *,
        task: CopyTaskRecord | None = None,
        options: CopyOptions | None = None,
        name: str = "",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑复制任务" if task is not None else "新建复制任务")
        self.setModal(True)
        self.setMinimumWidth(660)
        self._task = task
        self._values: dict | None = None

        source_options = task.options() if task is not None else options
        if source_options is None:
            source_options = CopyOptions(source="", destination="")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        intro = QLabel(
            "复制任务会按设定间隔自动执行，结果写入“复制记录”。"
            "文件名关键字和后缀都可以留空，表示复制全部文件。"
        )
        intro.setObjectName("HintLabel")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.name_edit = QLineEdit(task.name if task is not None else name)
        self.name_edit.setPlaceholderText("例如：照片备份；留空则使用源文件夹名")
        form.addRow("任务名称", self.name_edit)

        source_row = QHBoxLayout()
        source_row.setSpacing(6)
        self.source_edit = QLineEdit(source_options.source)
        self.source_edit.setPlaceholderText("要从中复制文件的文件夹")
        self.source_browse_button = QPushButton("选择")
        self.source_browse_button.clicked.connect(self._choose_source)
        source_row.addWidget(self.source_edit, 1)
        source_row.addWidget(self.source_browse_button)
        form.addRow("源文件夹", source_row)

        destination_row = QHBoxLayout()
        destination_row.setSpacing(6)
        self.destination_edit = QLineEdit(source_options.destination)
        self.destination_edit.setPlaceholderText("文件复制到的文件夹，不存在时自动创建")
        self.destination_browse_button = QPushButton("选择")
        self.destination_browse_button.clicked.connect(self._choose_destination)
        destination_row.addWidget(self.destination_edit, 1)
        destination_row.addWidget(self.destination_browse_button)
        form.addRow("目标文件夹", destination_row)

        self.mode_combo = QComboBox()
        for mode_key, mode_label in COPY_MODE_LABELS.items():
            self.mode_combo.addItem(mode_label, mode_key)
        mode_index = self.mode_combo.findData(source_options.mode)
        self.mode_combo.setCurrentIndex(max(0, mode_index))
        self.mode_combo.currentIndexChanged.connect(self._update_mode_hint)
        form.addRow("复制方式", self.mode_combo)

        self.name_filters_edit = QLineEdit(
            ", ".join(source_options.filename_filters)
        )
        self.name_filters_edit.setPlaceholderText(
            "多个关键字用逗号或 | 分隔；任意一个命中，留空表示全部文件"
        )
        form.addRow("文件名包含", self.name_filters_edit)

        suffix_row = QHBoxLayout()
        suffix_row.setSpacing(8)
        self.suffix_filters_edit = QLineEdit(
            ", ".join(source_options.suffix_filters)
        )
        self.suffix_filters_edit.setPlaceholderText(
            "例如 .txt, .jpg；留空表示全部后缀"
        )
        self.skip_hidden_checkbox = QCheckBox("跳过隐藏/系统文件")
        self.skip_hidden_checkbox.setChecked(source_options.skip_hidden)
        suffix_row.addWidget(self.suffix_filters_edit, 1)
        suffix_row.addWidget(self.skip_hidden_checkbox)
        form.addRow("文件后缀", suffix_row)

        interval_row = QHBoxLayout()
        interval_row.setSpacing(6)
        self.interval_spin = PageSpinBox()
        self.interval_spin.setRange(1, 1440)
        self.interval_spin.setSingleStep(10)
        self.interval_spin.setValue(
            task.interval_minutes if task is not None else 30
        )
        self.interval_spin.setSuffix(" 分钟")
        interval_row.addWidget(self.interval_spin)
        interval_row.addWidget(QLabel("执行一次；任务之间互不影响"))
        interval_row.addStretch(1)
        form.addRow("执行间隔", interval_row)

        start_row = QHBoxLayout()
        start_row.setSpacing(6)
        self.start_checkbox = QCheckBox("指定开始执行时间")
        self.start_edit = PageDateTimeEdit()
        self.start_edit.setCalendarPopup(True)
        self.start_edit.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.start_edit.setDateTime(QDateTime.currentDateTime().addSecs(60))
        self.start_edit.setEnabled(False)
        self.start_checkbox.toggled.connect(self.start_edit.setEnabled)
        start_row.addWidget(self.start_checkbox)
        start_row.addWidget(self.start_edit)
        start_row.addWidget(QLabel("（不勾选则立即开始）"))
        start_row.addStretch(1)
        form.addRow("开始执行", start_row)

        self.enabled_checkbox = QCheckBox("创建后启用")
        self.enabled_checkbox.setChecked(task.schedule_enabled if task is not None else True)
        form.addRow("状态", self.enabled_checkbox)
        layout.addLayout(form)

        self.mode_hint = QLabel("")
        self.mode_hint.setObjectName("HintLabel")
        self.mode_hint.setWordWrap(True)
        layout.addWidget(self.mode_hint)

        if task is not None and task.start_at:
            try:
                parsed = datetime.fromisoformat(task.start_at)
                if parsed.tzinfo is not None:
                    parsed = parsed.astimezone().replace(tzinfo=None)
                self.start_edit.setDateTime(QDateTime(parsed))
                self.start_checkbox.setChecked(True)
            except (TypeError, ValueError):
                pass

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._update_mode_hint()

    def _choose_source(self) -> None:
        start = self.source_edit.text().strip() or os.path.expanduser("~")
        chosen = QFileDialog.getExistingDirectory(self, "选择源文件夹", start)
        if chosen:
            self.source_edit.setText(os.path.normpath(chosen))

    def _choose_destination(self) -> None:
        start = (
            self.destination_edit.text().strip()
            or self.source_edit.text().strip()
            or os.path.expanduser("~")
        )
        chosen = QFileDialog.getExistingDirectory(self, "选择目标文件夹", start)
        if chosen:
            self.destination_edit.setText(os.path.normpath(chosen))

    def _update_mode_hint(self) -> None:
        key = self.mode_combo.currentData() or "mirror"
        self.mode_hint.setText(COPY_MODE_HINTS.get(key, ""))

    def accept(self) -> None:
        options = CopyOptions(
            source=self.source_edit.text().strip(),
            destination=self.destination_edit.text().strip(),
            mode=self.mode_combo.currentData() or "mirror",
            filename_filters=parse_filter_text(self.name_filters_edit.text()),
            suffix_filters=parse_filter_text(self.suffix_filters_edit.text()),
            skip_hidden=self.skip_hidden_checkbox.isChecked(),
        )
        try:
            validate_copy_options(options)
        except CopyError as exc:
            QMessageBox.warning(self, "无法保存复制任务", str(exc))
            return
        name = " ".join(self.name_edit.text().split()).strip()
        if not name:
            name = os.path.basename(options.source.rstrip("\\/")) or "未命名任务"
        start_at = ""
        if self.start_checkbox.isChecked():
            moment = self.start_edit.dateTime().toPyDateTime()
            if moment.tzinfo is None:
                moment = moment.astimezone()
            start_at = moment.isoformat(timespec="seconds")
        self._values = {
            "options": options,
            "name": name,
            "interval_minutes": self.interval_spin.value(),
            "start_at": start_at,
            "enabled": self.enabled_checkbox.isChecked(),
        }
        super().accept()

    def values(self) -> dict:
        if self._values is None:
            raise RuntimeError("Copy task dialog was not accepted.")
        return self._values


# 纯说明性文字的 objectName：界面上只留功能性内容，这些标签在构建完成后
# 统一清空并隐藏（见 MainWindow._strip_explanatory_labels）。
_EXPLANATORY_LABELS = frozenset({"HintLabel", "PanelTitle"})


class _HighlightOverlay(QWidget):
    """置顶高亮框：只画一圈红色边框，内部完全透明（自绘，避免样式表在
    透明顶层窗口上偶发不渲染的问题）。"""

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput,
        )
        self.setObjectName("WidgetInspectorHighlight")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        painter = QPainter(self)
        pen = QPen(QColor("#e03131"), 2)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(self.rect().adjusted(1, 1, -2, -2))


class _InspectorWindow(QWidget):
    """控件调试信息窗口：显示被选中控件的信息，关闭即退出调试模式。"""

    closed = pyqtSignal()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().closeEvent(event)
        self.closed.emit()


class _WidgetInspector(QObject):
    """调试用“控件选择器”：以独立窗口显示选中控件的名称与信息。

    - 开启后鼠标变十字，悬停控件用红色边框高亮（内部完全透明，不遮挡内容）。
    - 点击控件：信息写入独立调试窗口，并自动把控件名称复制到剪贴板。
    - 调试窗口自带“复制名称 / 关闭调试”按钮，关闭窗口即退出调试模式，
      不再依赖菜单或快捷键，避免出现“无法退出”。
    """

    def __init__(self, host: "MainWindow") -> None:
        super().__init__(host)
        self.host = host
        self.enabled = False
        self._current: QWidget | None = None
        self._prev_cursor: QCursor | None = None

        # 高亮层：只画红色边框，内部透明；置顶以保证不被主窗口遮挡。
        self._highlight = _HighlightOverlay()
        self._highlight.hide()

        self.window = self._build_window()

    # ---- 调试窗口 -----------------------------------------------------------
    def _build_window(self) -> "_InspectorWindow":
        win = _InspectorWindow(
            self.host,
            Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint,
        )
        win.setObjectName("WidgetInspectorWindow")
        win.setWindowTitle("控件调试 · 点击控件复制全部信息")
        win.resize(520, 380)
        layout = QVBoxLayout(win)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        self.info_label = QLabel("把鼠标移到界面上，点击任意控件即可查看信息")
        self.info_label.setObjectName("InspectorInfo")
        self.info_label.setWordWrap(True)
        self.info_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        self.info_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.info_label, 1)

        name_row = QHBoxLayout()
        self.name_edit = QLineEdit()
        self.name_edit.setObjectName("InspectorName")
        self.name_edit.setReadOnly(True)
        self.name_edit.setPlaceholderText("控件名称（objectName）")
        name_row.addWidget(self.name_edit, 1)
        copy_btn = QPushButton("复制名称")
        copy_btn.setObjectName("InspectorCopyName")
        copy_btn.clicked.connect(self._copy_from_edit)
        name_row.addWidget(copy_btn)
        layout.addLayout(name_row)

        button_row = QHBoxLayout()
        copy_all_btn = QPushButton("复制全部信息")
        copy_all_btn.setObjectName("InspectorCopy")
        copy_all_btn.clicked.connect(self._copy_info)
        button_row.addWidget(copy_all_btn)
        button_row.addStretch(1)
        close_btn = QPushButton("关闭调试")
        close_btn.setObjectName("InspectorClose")
        close_btn.clicked.connect(win.close)
        button_row.addWidget(close_btn)
        layout.addLayout(button_row)

        hint = QLabel("点击控件即把上方显示的全部信息复制到剪贴板；关闭本窗口退出调试。")
        hint.setObjectName("InspectorHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        win.closed.connect(self.deactivate)
        return win

    def _copy_from_edit(self) -> None:
        text = self.name_edit.text().strip()
        if text:
            QApplication.clipboard().setText(text)
            if hasattr(self.host, "status_label"):
                self.host.status_label.setText(f"已复制控件名称：{text}")

    def _copy_info(self) -> None:
        """复制调试窗口里显示的全部内容（类名 / 名称 / 文本 / 尺寸 …）。"""

        text = self.info_label.text().strip()
        if text:
            QApplication.clipboard().setText(text)
            if hasattr(self.host, "status_label"):
                self.host.status_label.setText("已复制控件调试信息")

    # ---- 开关 ---------------------------------------------------------------
    def activate(self) -> None:
        if self.enabled:
            self.window.show()
            self.window.raise_()
            return
        self.enabled = True
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
            self._prev_cursor = app.overrideCursor()
            app.setOverrideCursor(QCursor(Qt.CursorShape.CrossCursor))
        self.info_label.setText("把鼠标移到界面上，点击任意控件即可查看信息")
        self.name_edit.clear()
        self.window.show()
        self.window.raise_()

    def deactivate(self) -> None:
        if not self.enabled:
            if self.window.isVisible():
                self.window.hide()
            return
        self.enabled = False
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
            app.restoreOverrideCursor()
        self._highlight.hide()
        self._current = None
        if self.window.isVisible():
            self.window.hide()
        # 同步菜单勾选状态（阻塞信号，避免再次回调到本方法）。
        action = getattr(self.host, "debug_action", None)
        if action is not None and action.isChecked():
            action.blockSignals(True)
            action.setChecked(False)
            action.blockSignals(False)
        if hasattr(self.host, "status_label"):
            self.host.status_label.setText("控件调试已关闭")

    # ---- 工具 ---------------------------------------------------------------
    @staticmethod
    def _widget_at(pos: QPoint) -> QWidget | None:
        widget = QApplication.widgetAt(pos)
        # 忽略高亮层自身（已设置鼠标穿透，一般不会被命中，这里再兜一层）。
        while widget is not None and widget.objectName() == "WidgetInspectorHighlight":
            widget.hide()
            widget = QApplication.widgetAt(pos)
        return widget

    def _is_own(self, widget: QWidget | None) -> bool:
        """是否属于调试窗口自身（用于放行其内部按钮操作）。"""

        return widget is not None and (
            widget is self.window or self.window.isAncestorOf(widget)
        )

    @staticmethod
    def _name_of(widget: QWidget) -> str:
        return widget.objectName() or type(widget).__name__

    @staticmethod
    def _text_of(widget: QWidget) -> str:
        """控件自身显示的文字（文本 / 标题 / 占位提示 / 当前选中项）。"""

        for attr in ("text", "windowTitle", "title", "placeholderText", "currentText"):
            getter = getattr(widget, attr, None)
            if not callable(getter):
                continue
            try:
                value = getter()
            except Exception:
                continue
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    @classmethod
    def _children_text(cls, widget: QWidget, limit: int = 24) -> str:
        """容器控件里所有可见子控件的文字（拼成一行）。

        点到表格、卡片这种没有自身文字的控件时，把里面显示的文字都带上，
        才能完整反映“界面上看到的内容”。
        """

        pieces: list[str] = []
        for child in widget.findChildren(QWidget):
            if len(pieces) >= limit:
                break
            if not child.isVisible():
                continue
            text = cls._text_of(child)
            if text:
                pieces.append(text.replace("\n", " ").strip())
        return " / ".join(pieces)

    @classmethod
    def _info_text(cls, widget: QWidget) -> str:
        """调试窗口里显示的内容：类名 / objectName / 文本 / 尺寸 / 位置。"""

        cls_name = type(widget).__name__
        name = widget.objectName() or "(无 objectName)"
        lines = [f"类名：{cls_name}", f"objectName：{name}"]
        text = cls._text_of(widget)
        if text:
            lines.append(f"文本：{text}")
        else:
            extra = cls._children_text(widget)
            if extra:
                lines.append(f"里面的文字：{extra}")
        if callable(getattr(widget, "toolTip", None)):
            tip = widget.toolTip().strip()
            if tip:
                lines.append(f"提示：{tip}")
        size = widget.size()
        lines.append(f"尺寸：{size.width()}×{size.height()}")
        origin = widget.mapToGlobal(QPoint(0, 0))
        lines.append(f"位置：({origin.x()}, {origin.y()})")
        return "\n".join(lines)

    def _pick(self, widget: QWidget) -> None:
        """选中控件：窗口里显示全部信息，并整体复制到剪贴板。"""

        self._current = widget
        info = self._info_text(widget)
        self.info_label.setText(info)
        name = self._name_of(widget)
        self.name_edit.setText(name)
        # 复制的是上方显示的全部内容（不只是控件名）。
        QApplication.clipboard().setText(info)
        # 单击立刻给出反馈：高亮框停在选中的控件上，调试窗口置顶显示。
        origin = widget.mapToGlobal(QPoint(0, 0))
        self._highlight.setGeometry(
            origin.x(), origin.y(), widget.width(), widget.height()
        )
        self._highlight.show()
        self._highlight.raise_()
        self.window.show()
        self.window.raise_()
        if hasattr(self.host, "status_label"):
            self.host.status_label.setText(
                f"控件调试：{type(widget).__name__} · 已复制全部信息"
            )

    # ---- 事件过滤 -----------------------------------------------------------
    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if not self.enabled:
            return False
        etype = event.type()
        if etype == QEvent.Type.MouseMove:
            try:
                pos = event.globalPosition().toPoint()
            except Exception:
                return False
            widget = self._widget_at(pos)
            if widget is not None and not self._is_own(widget):
                self._current = widget
                origin = widget.mapToGlobal(QPoint(0, 0))
                self._highlight.setGeometry(
                    origin.x(), origin.y(), widget.width(), widget.height()
                )
                self._highlight.show()
                self._highlight.raise_()
            return False
        if etype in (
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonDblClick,
        ):
            widget = obj if isinstance(obj, QWidget) else None
            if widget is None:
                try:
                    widget = self._widget_at(event.globalPosition().toPoint())
                except Exception:
                    return False
            if widget is None:
                return False
            if self._is_own(widget):
                return False  # 放行调试窗口自身的按钮/输入框
            self._pick(widget)
            # 拦截按下与双击，避免误触被检查的控件（按钮不会进入按下状态）。
            return True
        if etype == QEvent.Type.MouseButtonRelease:
            # 光拦截“按下”不够：按钮可能只等释放事件就触发（例如某些
            # QToolButton/菜单项）。调试模式下把所有释放事件也吃掉，
            # 这样单击只会在调试窗口里给出反馈，不会真的执行控件操作。
            widget = obj if isinstance(obj, QWidget) else None
            if widget is None:
                try:
                    widget = self._widget_at(event.globalPosition().toPoint())
                except Exception:
                    return False
            if widget is None or self._is_own(widget):
                return False
            return True
        return False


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
        # 定时任务结果标签页的前缀 key，供“查看对应结果”定位标签页。
        self._task_run_keys: dict[int, str] = {}
        # 同时运行的任务：key -> TaskRun，以及“搜索结果 / 复制结果”里的标签页。
        self._runs: dict[str, TaskRun] = {}
        self._run_counter = 0
        self._run_filter_key = "search"
        self._copy_run_filter_key = "copy"
        self._scheduled_tasks: dict[int, ScheduledTaskRecord] = {}
        self._scheduled_runs: dict[int, ScheduledTaskRunRecord] = {}
        self._quiet_periods: dict[int, QuietPeriodRecord] = {}
        self._copy_worker: CopyWorker | None = None
        self._copy_tasks: dict[int, CopyTaskRecord] = {}
        self._copy_runs: dict[int, CopyRunRecord] = {}
        self._copy_running_task_id: int | None = None
        self._copy_automated = False
        self._copy_running_task: CopyTaskRecord | None = None
        self._copy_category: str = "copy_params"
        self._search_category: str = "params"
        self._record_category: str = "search"
        self._schedule_category: str = "search"
        self._copy_log_rows = 0
        self._copy_report_timer: QTimer | None = None
        self._copy_last_summary: CopySummary | None = None
        self._is_searching = False
        self._viewing_record_id: int | None = None
        self._history_records: dict[int, SearchRecordSummary] = {}
        self._history_total = 0
        self._history_limit = 600
        self._history_groups: list[HistoryGroup] = []
        self._last_history_group_key = ""
        self._history_source_filter: str = "all"
        self._history_built_with_filter: str = ""
        self._history_keyword = ""
        self._schedule_filter: str = "all"
        self._schedule_keyword = ""
        self._copy_run_keyword = ""
        self._schedule_placeholder_message = (
            "还没有定时任务。\n可以点“新建任务”直接填写目录和多个关键词，"
            "也可以在搜索记录的“设为定时任务”中创建。"
        )
        self.has_history = False
        self._empty_message = ""
        self._live_counts = self._empty_counts()
        self._shortcuts: list[QShortcut] = []
        self._did_initial_show_refresh = False
        self._did_apply_window_rect = False
        self._pending_window_rect: tuple[int, int, int, int] | None = None
        self._window_rect_saved = False
        # 搜索分组左栏里被展开的分组 key；分类栏收起时的左右宽度。
        self._expanded_groups: set[str] = set()
        self._splitter_expanded_sizes: dict[str, tuple[int, int]] = {}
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
        self._last_history_group_key = str(
            self.settings.value("window/history_group_key", "", type=str) or ""
        )
        self._refresh_history()
        self._refresh_favorites_folders()
        self._refresh_scheduled_tasks()
        self._refresh_scheduled_task_runs()
        self._refresh_quiet_periods()
        self._refresh_copy_tasks()
        self._refresh_copy_runs()
        self._update_counts()
        self._update_result_count()
        self._update_history_actions()
        self._setup_task_polling()
        self.status_label.setText("")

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
        # 主窗口标题栏显示应用图标（此前后续被 setWindowIcon(QIcon()) 清空，
        # 导致标题栏与任务栏没有图标）。
        self.setWindowTitle("历史记录与变更追踪")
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
        self.tabs.setMovable(True)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabs.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        # 原来的“搜索结果”“复制结果”“复制记录”“定时任务记录”“免打扰”
        # 现在都是下面五个页面内部的子页，不再单独占用标签。
        self.settings_tab = None  # 兼容旧引用，见下方 search_tab
        self.results_tab = self._build_results_tab()
        # 复制 / 记录子页先构建，外层页面再拼装（顺序依赖见各 _build_* 注释）。
        self.copy_results_tab = self._build_copy_results_tab()
        self.copy_runs_tab = self._build_copy_runs_tab()
        self.copy_tab = self._build_copy_tab()
        self.history_tab = self._build_history_tab()
        self.favorites_tab = self._build_favorites_tab()
        self.schedule_tab = self._build_schedule_tab()
        self.schedule_runs_tab = self._build_schedule_runs_tab()
        self.quiet_tab = self._build_quiet_tab()
        # 搜索页最后构建：它把搜索卡片和结果区（含筛选栏）合成一页。
        self.settings_tab = self._build_settings_tab()
        self.records_tab = self._build_records_tab()
        # 每个标签有稳定的 tabData key；Ctrl+1~9、拖动后保存/恢复以及
        # 子页跳转都只认 key，不认显示位置。
        self._tab_specs = (
            ("search", "搜索", self.search_tab),
            ("copy", "复制", self.copy_tab),
            ("records", "记录", self.records_tab),
            ("schedule", "定时任务", self.schedule_tab),
            ("favorites", "收藏夹", self.favorites_tab),
        )
        # 旧 key → 新位置，用于迁移旧版本保存的标签顺序与当前页。
        # 注意：_tab_index 会先做这层映射，所以这里只登记“没有同名标签”的旧 key，
        # 否则 copy_runs / history 之类的子页 key 会先命中同名标签而走错分支。
        # 具体映射在下方的 _legacy_tab_keys 里给出。
        self._legacy_tab_order = (
            "settings",
            "results",
            "copy",
            "copy_results",
            "copy_runs",
            "history",
            "favorites",
            "schedule",
            "schedule_runs",
            "quiet",
        )
        # 旧版子页 key → 所属顶层标签（_show_tab 先按它切换子页）。
        self._legacy_subpage_keys = {
            "settings": "search",
            "params": "search",
            "results": "search",
            "history": "records",
            "copy_results": "copy",
            "copy_runs": "records",
            "schedule_runs": "records",
            "quiet": "schedule",
        }
        # 只用于 _tab_index 的映射；故意不包含 results / copy_results 等
        # 仍作为子页处理的 key，否则它们会被误判成标签而走不到 _switch_subpage。
        self._legacy_tab_keys = {
            "settings": "search",
            "quiet": "schedule",
        }
        tab_bar = self.tabs.tabBar()
        for key, label, page in self._tab_specs:
            index = self.tabs.addTab(page, label)
            tab_bar.setTabData(index, key)
            tab_bar.setTabToolTip(index, self._tab_tooltip(key))
        self.tabs.currentChanged.connect(self._on_tab_changed)
        tab_bar.tabMoved.connect(self._on_tab_moved)
        root_layout.addWidget(self.tabs, 1)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setVisible(False)
        root_layout.addWidget(self.progress_bar)

        root_layout.addLayout(self._build_notice_bar())
        root_layout.addLayout(self._build_footer())

        self.setCentralWidget(central)
        # 说明性文字（HintLabel / PanelTitle）全部去掉，连占位空白一并收掉。
        self._strip_explanatory_labels()
        # 调试用控件选择器（帮助 → 控件调试模式）：默认关闭。
        self._inspector = _WidgetInspector(self)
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
        self.merge_history_checkbox.toggled.connect(self._on_history_merge_toggled)
        self.close_to_tray_checkbox.toggled.connect(self._on_close_to_tray_toggled)
        self.autostart_checkbox.toggled.connect(self._on_autostart_toggled)

    def _strip_explanatory_labels(self) -> None:
        """去掉界面上的说明性文字（HintLabel / PanelTitle 等）。

        做法是清空文字并隐藏：Qt 的布局会跳过隐藏控件，原来那一行自然收掉，
        不会留下空白。标签对象本身保留，其它代码里的 setText / setVisible
        仍可正常工作（即使被重新显示，也只是一块空白，不再冒出说明文字）。
        作为堆叠页使用的标签只清空文字，显隐仍交给页面逻辑，避免打乱页序。
        """

        for label in self.findChildren(QLabel):
            if label.objectName() not in _EXPLANATORY_LABELS:
                continue
            label.setText("")
            if isinstance(label.parentWidget(), QStackedWidget):
                continue
            label.hide()

    def _build_header(self) -> QHBoxLayout:
        header = QHBoxLayout()
        header.setSpacing(0)
        header.setContentsMargins(0, 0, 0, 0)

        # 原作者名所在的一整行已彻底移除，不再放任何按钮、也不预留空白。
        # 这里只保留一个“运行中任务数”提示：无任务时它自动隐藏，整行高度为 0；
        # 有任务时才短暂出现，点击可直达搜索结果。
        # 帮助 / 数据目录 / 导出数据库 / 收藏夹 / 窗口大小 / 退出等功能
        # 已全部收进上方菜单栏，不再重复占用这一行。
        self.run_activity_label = QPushButton("")
        self.run_activity_label.setObjectName("GhostButton")
        self.run_activity_label.setVisible(False)
        self.run_activity_label.setToolTip(
            "点开查看全部任务（搜索 / 复制），点其中一项直接切到对应标签页"
        )
        self.run_activity_label.clicked.connect(self._show_run_menu)
        header.addWidget(self.run_activity_label)
        return header

    def _build_settings_tab(self) -> QWidget:
        """搜索页：分段按钮切换“搜索参数 / 搜索结果”两个子页。"""

        page = PlainPage()
        self.search_tab = page
        layout = page.layout

        self.search_segments = SegmentedButtons()
        self.search_segments.add_item("搜索参数", "目录、关键词、匹配方式与搜索范围")
        self.search_segments.add_item("搜索结果", "筛选栏、统计与结果列表")
        self.search_segments.add_stretch()
        self.search_segments.currentChanged.connect(self._on_search_segment_changed)
        layout.addWidget(self.search_segments)

        # 搜索参数与搜索结果两个子页；结果页带 400px 列表，栈需要按内容
        # 高度报尺寸，否则结果区会被压扁（见 ContentStack）。
        self.search_stack = ContentStack()
        self.search_stack.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout.addWidget(self.search_stack, 1)

        # 搜索参数：只有搜索卡片（可滚动，小窗口下也能完整编辑）。
        self.search_params_page = ScrollPage()
        self.search_card = self._build_search_card()
        self.search_params_page.layout.addWidget(self.search_card)
        self.search_params_page.layout.addStretch(1)
        self.search_stack.addWidget(self.search_params_page)
        # 搜索结果：筛选栏 + 统计 + 结果表（结果区在 _build_ui 中已构建）。
        self.search_stack.addWidget(self.results_page)
        return page

    def _build_records_tab(self) -> QWidget:
        """记录页：分段按钮切换“搜索记录 / 复制记录 / 定时任务记录”。"""

        page = PlainPage()
        layout = page.layout
        self.records_tab = page

        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel("记录")
        title.setObjectName("PanelTitle")
        self.records_badge = QLabel("")
        self.records_badge.setObjectName("CountBadge")
        header.addWidget(title)
        header.addWidget(self.records_badge)
        header.addStretch(1)
        layout.addLayout(header)

        self.records_segments = SegmentedButtons()
        self.records_segments.add_item("搜索记录", "按目录与关键字分组的搜索历史")
        self.records_segments.add_item("复制记录", "每次复制或整理的执行统计")
        self.records_segments.add_item("定时任务记录", "定时任务每次执行的明细")
        self.records_segments.add_stretch()
        self.records_segments.currentChanged.connect(self._on_records_segment_changed)
        layout.addWidget(self.records_segments)

        self.records_stack = QStackedWidget()
        self.records_stack.addWidget(self.history_tab)
        self.records_stack.addWidget(self.copy_runs_tab)
        self.records_stack.addWidget(self.schedule_runs_tab)
        layout.addWidget(self.records_stack, 1)
        return page

    def _build_quiet_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("Panel")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 8, 18, 10)
        layout.setSpacing(6)

        # 标题已在可折叠卡片的标题行里显示，这里不再重复；
        # 表格高度按内容自适应并设成固定值，避免被外层布局压缩成一条。

        self.quiet_table = QTableWidget(0, 3)
        self.quiet_table.setHorizontalHeaderLabels(("开始", "结束", "状态"))
        self.quiet_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.quiet_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.quiet_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.quiet_table.setAlternatingRowColors(True)
        self.quiet_table.setShowGrid(False)
        self.quiet_table.verticalHeader().setVisible(False)
        self.quiet_table.verticalHeader().setDefaultSectionSize(30)
        self.quiet_table.horizontalHeader().setMinimumHeight(28)
        for column in range(3):
            self.quiet_table.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.Stretch
            )
        self.quiet_table.itemSelectionChanged.connect(
            self._update_quiet_actions
        )
        self.quiet_table.doubleClicked.connect(
            lambda _index: self._on_toggle_quiet_period()
        )
        enable_kinetic_scrolling(self.quiet_table)
        layout.addWidget(self.quiet_table)

        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        add_row.addWidget(QLabel("从"))
        self.quiet_start_edit = PageTimeEdit()
        self.quiet_start_edit.setDisplayFormat("HH:mm")
        self.quiet_start_edit.setTime(QTime(22, 0))
        self.quiet_start_edit.setFixedWidth(88)
        add_row.addWidget(self.quiet_start_edit)
        add_row.addWidget(QLabel("到"))
        self.quiet_end_edit = PageTimeEdit()
        self.quiet_end_edit.setDisplayFormat("HH:mm")
        self.quiet_end_edit.setTime(QTime(8, 0))
        self.quiet_end_edit.setFixedWidth(88)
        add_row.addWidget(self.quiet_end_edit)
        self.quiet_add_button = QPushButton("添加时段")
        self.quiet_add_button.clicked.connect(self._on_add_quiet_period)
        add_row.addWidget(self.quiet_add_button)
        add_row.addStretch(1)
        layout.addLayout(add_row)

        buttons = QHBoxLayout()
        buttons.setSpacing(7)
        self.quiet_toggle_button = QPushButton("停用选中")
        self.quiet_toggle_button.clicked.connect(self._on_toggle_quiet_period)
        self.quiet_delete_button = QPushButton("删除选中")
        self.quiet_delete_button.setObjectName("DangerButton")
        self.quiet_delete_button.clicked.connect(self._on_delete_quiet_period)
        buttons.addWidget(self.quiet_toggle_button)
        buttons.addWidget(self.quiet_delete_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.quiet_state_label = QLabel("")
        self.quiet_state_label.setObjectName("QuietStatus")
        self.quiet_state_label.setWordWrap(True)
        layout.addWidget(self.quiet_state_label)

        card.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        return card

    def _fit_quiet_table(self) -> None:
        """免打扰表格：至少 400px，行多了由表格自己滚动。"""

        table = getattr(self, "quiet_table", None)
        if table is None:
            return
        header = table.horizontalHeader().height() or 28
        row_height = table.verticalHeader().defaultSectionSize() or 30
        rows = max(3, table.rowCount() or 3)
        height = header + rows * row_height + 8
        height = max(LIST_MIN_HEIGHT, height)
        table.setMinimumHeight(height)
        table.setMaximumHeight(height)

    def _build_quiet_tab(self) -> QWidget:
        """免打扰时段不再单独成页，只保留容器以便兼容旧调用。

        真正的控件由 ``_build_quiet_card`` 生成，并作为可折叠卡片挂在
        “定时任务”页底部（见 ``_build_schedule_tab``）。
        """

        page = QWidget()
        page.setObjectName("TabPage")
        return page

    def _build_quiet_section(self) -> QFrame:
        """可折叠卡片：标题行 + 免打扰控件，保存时机不变（即时落库）。"""

        wrapper = QFrame()
        wrapper.setObjectName("Panel")
        outer = QVBoxLayout(wrapper)
        outer.setContentsMargins(12, 8, 12, 10)
        outer.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel("免打扰时段")
        title.setObjectName("PanelTitle")
        head.addWidget(title)
        self.quiet_state_badge = QLabel("未设置")
        self.quiet_state_badge.setObjectName("CountBadge")
        head.addWidget(self.quiet_state_badge)
        self.quiet_toggle = QToolButton()
        self.quiet_toggle.setObjectName("CardToggle")
        self.quiet_toggle.setCheckable(True)
        self.quiet_toggle.setChecked(False)
        self.quiet_toggle.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextOnly
        )
        self.quiet_toggle.setToolTip("展开或收起免打扰时段设置")
        head.addWidget(self.quiet_toggle)
        head.addStretch(1)
        outer.addLayout(head)

        self.quiet_card = self._build_quiet_card()
        self.quiet_card.layout().setContentsMargins(0, 2, 0, 0)
        outer.addWidget(self.quiet_card)
        self.quiet_card.setVisible(False)
        self.quiet_toggle.toggled.connect(self._on_quiet_toggled)
        self._fit_quiet_table()
        return wrapper

    def _on_quiet_toggled(self, checked: bool) -> None:
        """checked=True 表示展开卡片；收起时只隐藏卡片，控件本身不迁移。"""

        self.quiet_toggle.setText("收起" if checked else "展开")
        card = getattr(self, "quiet_card", None)
        if card is not None:
            card.setVisible(bool(checked))
        self.settings.setValue("window/quiet_collapsed", not checked)
        self.settings.sync()

    def _apply_quiet_collapsed(self, collapsed: bool) -> None:
        """统一设置免打扰卡片的展开状态（不写 QSettings，避免恢复期回写）。"""

        self.quiet_toggle.blockSignals(True)
        try:
            self.quiet_toggle.setChecked(not collapsed)
            self.quiet_toggle.setText("展开" if collapsed else "收起")
        finally:
            self.quiet_toggle.blockSignals(False)
        card = getattr(self, "quiet_card", None)
        if card is not None:
            # 可见性以 checked 状态为准；分支只影响独立元素，不改变可见性。
            if bool(self.quiet_toggle.isChecked()):
                card.setVisible(True)
            else:
                card.setVisible(False)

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

        query_label = QLabel("关键词")
        query_label.setObjectName("FieldLabel")
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText(
            "一个或多个关键词，多个用 | 分隔；通配符支持 * 和 ?，正则按名称匹配"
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

        # 搜索页不再显示说明性文字；保留对象仅为兼容既有代码引用，且隐藏、
        # 不进入布局，避免留下空白行。
        self.search_hint = QLabel("")
        self.search_hint.setObjectName("HintLabel")
        self.search_hint.setWordWrap(True)
        self.search_hint.setVisible(False)

        self.root_edit.returnPressed.connect(self.start_search)
        self.query_edit.returnPressed.connect(self.start_search)
        return card

    def _build_schedule_tab(self) -> QWidget:
        # 整个定时任务页可滚动：窗口较矮或免打扰卡片展开时，不会把
        # 任务列表或卡片压扁，也不会超出可视区。
        page = ScrollPage()
        layout = page.layout
        self.schedule_tab = page

        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel("定时任务")
        title.setObjectName("PanelTitle")
        self.schedule_count_badge = QLabel("搜索 0 · 复制 0")
        self.schedule_count_badge.setObjectName("CountBadge")
        header.addWidget(title)
        header.addWidget(self.schedule_count_badge)
        header.addStretch(1)
        layout.addLayout(header)

        hint = QLabel(
            "搜索任务按间隔检查文件变化；复制任务按间隔复制文件。"
            "每次执行的结果都会以独立快照写入“记录”。"
        )
        hint.setObjectName("HintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        # 用分段按钮切换“搜索任务 / 复制任务”：两者共用同一套任务列表与通用字段。
        self.schedule_segments = SegmentedButtons()
        self.schedule_segments.add_item("搜索任务", "按关键字检查文件变化")
        self.schedule_segments.add_item("复制任务", "按计划复制或整理文件")
        self.schedule_segments.add_stretch()
        self.schedule_filter_combo = QComboBox()
        self.schedule_filter_combo.setObjectName("FilterCombo")
        self.schedule_filter_combo.setMinimumWidth(112)
        for value, label in (
            ("all", "全部任务"),
            ("enabled", "仅启用"),
            ("disabled", "仅停用"),
        ):
            self.schedule_filter_combo.addItem(label, value)
        self.schedule_filter_combo.currentIndexChanged.connect(
            self._on_schedule_filter_changed
        )
        self.schedule_segments._layout.addWidget(self.schedule_filter_combo)
        self.schedule_segments.currentChanged.connect(
            self._on_schedule_segment_changed
        )
        layout.addWidget(self.schedule_segments)

        self.schedule_stack = QStackedWidget()
        self.search_schedule_page = self._build_search_schedule_page()
        self.copy_schedule_page = self._build_copy_schedule_page()
        self.schedule_stack.addWidget(self.search_schedule_page)
        self.schedule_stack.addWidget(self.copy_schedule_page)
        # 页面本身可滚动，任务列表至少 400px，一屏能看到更多任务。
        self.schedule_stack.setMinimumHeight(380)
        layout.addWidget(self.schedule_stack)
        self.schedule_stack.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum
        )

        self.schedule_status_label = QLabel("")
        self.schedule_status_label.setObjectName("ScheduleStatus")
        self.schedule_status_label.setWordWrap(True)
        layout.addWidget(self.schedule_status_label)

        # 免打扰时段：可折叠卡片，放在任务列表下方，不单独占标签页。
        self.quiet_section = self._build_quiet_section()
        layout.addWidget(self.quiet_section)
        return page

    @staticmethod
    def _task_table_height(min_rows: int, max_rows: int = 0) -> int:
        """任务表高度：表头 + 行高 × 行数。"""

        header = 30
        row = 34
        return header + row * max(1, int(min_rows))

    def _build_search_schedule_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(8)

        hint = QLabel(
            "可设置多个关键词、匹配方式、执行间隔和首次开始时间。"
        )
        hint.setObjectName("HintLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.schedule_list = QTableWidget(0, 7)
        self.schedule_list.setObjectName("ScheduleTaskTable")
        self.schedule_list.setHorizontalHeaderLabels(
            (
                "任务",
                "关联记录",
                "搜索目录",
                "间隔",
                "开始执行",
                "上次运行",
                "最近状态",
            )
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
        # 任务列表至少 400px 高（行多时表格自己滚动），页面整体可滚动。
        self.schedule_list.verticalHeader().setVisible(False)
        self.schedule_list.verticalHeader().setDefaultSectionSize(34)
        self.schedule_list.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        self.schedule_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.schedule_list.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        schedule_header = self.schedule_list.horizontalHeader()
        schedule_header.setMinimumSectionSize(56)
        schedule_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        schedule_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        schedule_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        schedule_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        schedule_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        schedule_header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        schedule_header.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.schedule_list.setColumnWidth(0, 190)
        self.schedule_list.setColumnWidth(1, 84)
        self.schedule_list.setColumnWidth(3, 76)
        self.schedule_list.setColumnWidth(4, 136)
        self.schedule_list.setColumnWidth(5, 136)
        self.schedule_list.setColumnWidth(6, 184)
        # 任务名（第 0 列）与目录（第 2 列）都要完整显示。
        configure_table_list(self.schedule_list, name_columns=(0,))
        self.schedule_list.itemSelectionChanged.connect(
            self._on_schedule_selection_changed
        )
        self.schedule_list.ensurePolished()
        # 高度由内容决定，外层 ScrollPage 负责滚动。
        self.schedule_list.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        enable_kinetic_scrolling(self.schedule_list)
        grab_drag_scrolling(self.schedule_list)

        self.schedule_empty_label = QLabel(
            "还没有定时任务。"
        )
        self.schedule_empty_label.setObjectName("HintLabel")
        self.schedule_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.schedule_empty_label.setWordWrap(True)

        self.schedule_page_stack = QStackedWidget()
        self.schedule_page_stack.setMinimumHeight(LIST_MIN_HEIGHT)
        self.schedule_page_stack.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.schedule_page_stack.addWidget(self.schedule_list)
        self.schedule_page_stack.addWidget(self.schedule_empty_label)
        layout.addWidget(self.schedule_page_stack)

        interval_row = QHBoxLayout()
        interval_row.setSpacing(8)
        interval_row.addWidget(QLabel("选中任务每"))
        self.schedule_interval_spin = PageSpinBox()
        self.schedule_interval_spin.setRange(1, 720)
        self.schedule_interval_spin.setSingleStep(5)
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
        self.schedule_add_hint = QLabel("")
        self.schedule_add_hint.setObjectName("HintLabel")
        interval_row.addWidget(self.schedule_add_hint)
        layout.addLayout(interval_row)

        buttons = QHBoxLayout()
        buttons.setSpacing(7)
        self.schedule_new_button = QPushButton("新建任务")
        self.schedule_new_button.setToolTip("从搜索记录或复制记录中选择模板，或直接填写参数")
        self.schedule_new_button.clicked.connect(self._on_schedule_new)
        self.schedule_edit_button = QPushButton("编辑任务")
        self.schedule_edit_button.clicked.connect(self._on_schedule_edit)
        self.schedule_history_button = QPushButton("从选中历史创建")
        self.schedule_history_button.clicked.connect(self._on_schedule_add_history)
        self.schedule_run_button = QPushButton("立即执行")
        self.schedule_run_button.clicked.connect(self._on_schedule_run_now)
        self.schedule_toggle_button = QPushButton("停用")
        self.schedule_toggle_button.setToolTip("启用或停用当前任务")
        self.schedule_delete_button = QPushButton("删除任务")
        self.schedule_delete_button.setObjectName("DangerButton")
        self.schedule_delete_button.clicked.connect(self._on_schedule_delete)
        for button in (
            self.schedule_new_button,
            self.schedule_edit_button,
            self.schedule_history_button,
            self.schedule_run_button,
            self.schedule_toggle_button,
            self.schedule_delete_button,
        ):
            button.setMinimumHeight(32)
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        return page

    def _build_copy_schedule_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel("复制任务")
        title.setObjectName("PanelTitle")
        self.copy_schedule_badge = QLabel("0 个任务")
        self.copy_schedule_badge.setObjectName("CountBadge")
        header.addWidget(title)
        header.addWidget(self.copy_schedule_badge)
        header.addStretch(1)
        layout.addLayout(header)

        self.copy_task_table = QTableWidget(0, 8)
        self.copy_task_table.setObjectName("CopyTaskTable")
        self.copy_task_table.setHorizontalHeaderLabels(
            (
                "任务",
                "源文件夹",
                "目标文件夹",
                "方式",
                "间隔",
                "开始执行",
                "上次运行",
                "最近状态",
            )
        )
        self.copy_task_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.copy_task_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.copy_task_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.copy_task_table.setAlternatingRowColors(True)
        self.copy_task_table.setShowGrid(False)
        self.copy_task_table.verticalHeader().setVisible(False)
        self.copy_task_table.verticalHeader().setDefaultSectionSize(34)
        self.copy_task_table.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        task_header = self.copy_task_table.horizontalHeader()
        task_header.setMinimumSectionSize(56)
        task_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        task_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        task_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        task_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        task_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        task_header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        task_header.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        task_header.setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        self.copy_task_table.setColumnWidth(0, 170)
        self.copy_task_table.setColumnWidth(3, 96)
        self.copy_task_table.setColumnWidth(4, 76)
        self.copy_task_table.setColumnWidth(5, 136)
        self.copy_task_table.setColumnWidth(6, 136)
        self.copy_task_table.setColumnWidth(7, 184)
        # 任务名（第 0 列）完整显示；列表至少 400px，只上下滑动。
        configure_table_list(self.copy_task_table, name_columns=(0,))
        self.copy_task_table.itemSelectionChanged.connect(
            self._update_copy_task_buttons
        )
        self.copy_task_table.doubleClicked.connect(
            self._on_copy_task_double_clicked
        )
        self.copy_task_table.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        enable_kinetic_scrolling(self.copy_task_table)
        grab_drag_scrolling(self.copy_task_table)

        self.copy_task_empty_label = QLabel(
            "还没有复制任务。"
        )
        self.copy_task_empty_label.setObjectName("HintLabel")
        self.copy_task_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.copy_task_empty_label.setWordWrap(True)

        self.copy_task_stack = QStackedWidget()
        self.copy_task_stack.setMinimumHeight(LIST_MIN_HEIGHT)
        self.copy_task_stack.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self.copy_task_stack.addWidget(self.copy_task_table)
        self.copy_task_stack.addWidget(self.copy_task_empty_label)
        layout.addWidget(self.copy_task_stack, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(7)
        self.copy_task_new_button = QPushButton("新建复制任务")
        self.copy_task_new_button.clicked.connect(self._on_copy_task_new)
        self.copy_task_edit_button = QPushButton("编辑任务")
        self.copy_task_edit_button.clicked.connect(self._on_copy_task_edit)
        self.copy_task_toggle_button = QPushButton("停用")
        self.copy_task_toggle_button.clicked.connect(self._on_copy_task_toggle)
        self.copy_task_run_button = QPushButton("立即执行")
        self.copy_task_run_button.clicked.connect(self._on_copy_task_run)
        self.copy_task_delete_button = QPushButton("删除任务")
        self.copy_task_delete_button.setObjectName("DangerButton")
        self.copy_task_delete_button.clicked.connect(self._on_copy_task_delete)
        for button in (
            self.copy_task_new_button,
            self.copy_task_edit_button,
            self.copy_task_toggle_button,
            self.copy_task_run_button,
            self.copy_task_delete_button,
        ):
            button.setMinimumHeight(32)
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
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

        self.schedule_runs_list = QTableWidget(0, 7)
        self.schedule_runs_list.setHorizontalHeaderLabels(
            ("执行时间", "任务", "类型", "目录", "结果", "变化", "状态")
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
        self.schedule_runs_list.verticalHeader().setVisible(False)
        self.schedule_runs_list.verticalHeader().setDefaultSectionSize(34)
        self.schedule_runs_list.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        runs_header = self.schedule_runs_list.horizontalHeader()
        runs_header.setMinimumSectionSize(56)
        runs_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        runs_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        runs_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        runs_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        runs_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        runs_header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        runs_header.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.schedule_runs_list.setColumnWidth(0, 172)
        self.schedule_runs_list.setColumnWidth(1, 170)
        self.schedule_runs_list.setColumnWidth(2, 76)
        self.schedule_runs_list.setColumnWidth(4, 70)
        self.schedule_runs_list.setColumnWidth(5, 70)
        self.schedule_runs_list.setColumnWidth(6, 200)
        # 任务名（第 1 列）完整显示；列表至少 400px。
        configure_table_list(self.schedule_runs_list, name_columns=(1,))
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
            self._notify_status(f"读取定时任务记录失败：{exc}")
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
            kind_item = QTableWidgetItem(
                "复制任务" if run.task_type == "copy" else "搜索任务"
            )
            kind_item.setTextAlignment(
                Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
            )
            has_snapshot = run.snapshot_id is not None or run.record_id is not None
            if has_snapshot:
                status_item.setToolTip(
                    "双击查看这条执行在“记录”页中的同一份快照"
                )
            for column, item in enumerate(
                (
                    time_item,
                    task_item,
                    kind_item,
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
        self._update_records_badge()
        self.schedule_runs_stack.setCurrentWidget(
            self.schedule_runs_list if runs else self.schedule_runs_empty_label
        )
        if target_row is not None:
            table.selectRow(target_row)
        elif runs and table.currentRow() < 0:
            table.selectRow(0)
        self._update_schedule_run_actions()

    @staticmethod
    def _schedule_run_snapshot_id(run: ScheduledTaskRunRecord) -> int | None:
        """任务记录与搜索记录指向同一条快照，优先使用持久化的 snapshot_id。"""

        if run.snapshot_id is not None:
            return int(run.snapshot_id)
        if run.record_id is not None:
            return int(run.record_id)
        return None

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
            has_run and self._schedule_run_snapshot_id(run) is not None
        )
        self.schedule_run_delete_button.setEnabled(has_run)
        self.schedule_runs_clear_button.setEnabled(
            bool(self._scheduled_runs)
        )

    def _view_selected_schedule_run(self) -> None:
        run = self._selected_schedule_run()
        if run is None:
            return
        record_id = self._schedule_run_snapshot_id(run)
        if record_id is not None:
            self._load_history_record(record_id)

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

    def _build_copy_tab(self) -> QWidget:
        page = PlainPage()
        self.copy_tab = page
        layout = page.layout

        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel("文件复制与整理")
        title.setObjectName("PanelTitle")
        self.copy_count_badge = QLabel("0 个任务")
        self.copy_count_badge.setObjectName("CountBadge")
        header.addWidget(title)
        header.addWidget(self.copy_count_badge)
        header.addStretch(1)
        layout.addLayout(header)

        # 参数区、双进度区和“复制结果”共用这一页，
        # 用分段按钮切换子页；复制记录统一放在“记录”页。
        self.copy_segments = SegmentedButtons()
        self.copy_segments.add_item("复制参数", "源文件夹、目标文件夹、筛选与复制方式")
        self.copy_segments.add_item("复制结果", "本次复制每个文件的处理结果")
        self.copy_segments.add_stretch()
        self.copy_segments.currentChanged.connect(self._on_copy_segment_changed)
        layout.addWidget(self.copy_segments)

        self.copy_stack = ContentStack()
        self.copy_stack.setObjectName("CopyStack")
        self.copy_params_page = self._build_copy_params_page()
        self.copy_stack.addWidget(self.copy_params_page)
        self.copy_stack.addWidget(self.copy_results_tab)
        # 复制结果子页带 400px 列表：栈按内容高度报尺寸，否则会被压扁。
        self.copy_stack.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout.addWidget(self.copy_stack, 1)

        self._on_copy_mode_changed()
        self._update_copy_run_actions()
        return page

    def _build_copy_params_page(self) -> QWidget:
        """参数区 + 上一次复制/扫描两段进度。"""

        page = ScrollPage()
        self.copy_params_scroll = page
        right_layout = page.layout
        right_layout.setSpacing(8)

        card = QFrame()
        card.setObjectName("CopyCard")
        grid = QGridLayout(card)
        grid.setContentsMargins(16, 14, 16, 12)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 0)
        grid.setColumnStretch(3, 0)

        source_label = QLabel("源文件夹")
        source_label.setObjectName("FieldLabel")
        self.copy_source_edit = QLineEdit()
        self.copy_source_edit.setPlaceholderText("要从中复制文件的文件夹")
        self.copy_source_edit.setClearButtonEnabled(True)
        self.copy_source_browse_button = QPushButton("选择")
        self.copy_source_browse_button.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.copy_source_browse_button.clicked.connect(self._choose_copy_source)
        grid.addWidget(source_label, 0, 0)
        grid.addWidget(self.copy_source_edit, 0, 1, 1, 2)
        grid.addWidget(self.copy_source_browse_button, 0, 3)

        dest_label = QLabel("目标文件夹")
        dest_label.setObjectName("FieldLabel")
        self.copy_destination_edit = QLineEdit()
        self.copy_destination_edit.setPlaceholderText("文件复制到的文件夹，不存在时自动创建")
        self.copy_destination_edit.setClearButtonEnabled(True)
        self.copy_destination_browse_button = QPushButton("选择")
        self.copy_destination_browse_button.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.copy_destination_browse_button.clicked.connect(
            self._choose_copy_destination
        )
        grid.addWidget(dest_label, 1, 0)
        grid.addWidget(self.copy_destination_edit, 1, 1, 1, 2)
        grid.addWidget(self.copy_destination_browse_button, 1, 3)

        name_label = QLabel("任务名称")
        name_label.setObjectName("FieldLabel")
        self.copy_task_name_edit = QLineEdit()
        self.copy_task_name_edit.setPlaceholderText(
            "本次复制记录使用的名称；可留空自动命名"
        )
        self.copy_task_name_edit.setClearButtonEnabled(True)
        self.copy_mode_combo = QComboBox()
        for mode_key, mode_label in COPY_MODE_LABELS.items():
            self.copy_mode_combo.addItem(mode_label, mode_key)
        self.copy_mode_combo.currentIndexChanged.connect(
            self._on_copy_mode_changed
        )
        self.copy_mode_combo.setMinimumWidth(168)
        grid.addWidget(name_label, 2, 0)
        grid.addWidget(self.copy_task_name_edit, 2, 1)
        mode_label = QLabel("复制方式")
        mode_label.setObjectName("FieldLabel")
        grid.addWidget(mode_label, 2, 2)
        grid.addWidget(self.copy_mode_combo, 2, 3)

        name_filter_label = QLabel("文件名包含")
        name_filter_label.setObjectName("FieldLabel")
        self.copy_name_filters_edit = QLineEdit()
        self.copy_name_filters_edit.setPlaceholderText(
            "多个关键字用逗号或 | 分隔；任意一个命中，留空表示全部文件"
        )
        self.copy_name_filters_edit.setClearButtonEnabled(True)
        grid.addWidget(name_filter_label, 3, 0)
        grid.addWidget(self.copy_name_filters_edit, 3, 1, 1, 3)

        suffix_label = QLabel("文件后缀")
        suffix_label.setObjectName("FieldLabel")
        self.copy_suffix_filters_edit = QLineEdit()
        self.copy_suffix_filters_edit.setPlaceholderText(
            "例如 .txt, .jpg；留空表示全部后缀"
        )
        self.copy_suffix_filters_edit.setClearButtonEnabled(True)
        self.copy_skip_hidden_checkbox = QCheckBox("跳过隐藏/系统文件")
        self.copy_skip_hidden_checkbox.setToolTip(
            "默认复制所有文件；勾选后跳过隐藏、系统属性以及点开头的文件和目录。"
        )
        grid.addWidget(suffix_label, 4, 0)
        grid.addWidget(self.copy_suffix_filters_edit, 4, 1)
        grid.addWidget(self.copy_skip_hidden_checkbox, 4, 2, 1, 2)

        self.copy_mode_hint = QLabel("")
        self.copy_mode_hint.setObjectName("HintLabel")
        self.copy_mode_hint.setWordWrap(True)
        grid.addWidget(self.copy_mode_hint, 5, 0, 1, 4)
        right_layout.addWidget(card)

        controls = QHBoxLayout()
        controls.setSpacing(7)
        self.copy_start_button = QPushButton("开始复制")
        self.copy_start_button.setObjectName("CopyPrimary")
        self.copy_start_button.setMinimumWidth(104)
        # ``clicked`` carries a bool; without this wrapper the checked flag is
        # passed as ``task`` and raises inside the slot (PyQt aborts the app).
        self.copy_start_button.clicked.connect(lambda: self._start_copy())
        self.copy_pause_button = QPushButton("暂停")
        self.copy_pause_button.setEnabled(False)
        self.copy_pause_button.clicked.connect(self._toggle_copy_pause)
        self.copy_stop_button = QPushButton("停止")
        self.copy_stop_button.setObjectName("DangerButton")
        self.copy_stop_button.setEnabled(False)
        self.copy_stop_button.clicked.connect(self._stop_copy)
        self.copy_open_dest_button = QPushButton("打开目标文件夹")
        self.copy_open_dest_button.setObjectName("GhostButton")
        self.copy_open_dest_button.clicked.connect(
            lambda: self._open_path(
                self.copy_destination_edit.text().strip(), "无法打开目标文件夹"
            )
        )
        self.copy_add_schedule_button = QPushButton("添加到定时任务")
        self.copy_add_schedule_button.setObjectName("GhostButton")
        self.copy_add_schedule_button.setToolTip(
            "用当前填写的源文件夹、目标文件夹和筛选条件创建一个定时复制任务。"
        )
        self.copy_add_schedule_button.clicked.connect(self._add_copy_task_from_form)
        controls.addWidget(self.copy_start_button)
        controls.addWidget(self.copy_pause_button)
        controls.addWidget(self.copy_stop_button)
        controls.addWidget(self.copy_add_schedule_button)
        controls.addStretch(1)
        controls.addWidget(self.copy_open_dest_button)
        right_layout.addLayout(controls)

        # 进度不在参数页占用位置：进度与每个文件的处理结果都显示在
        # “复制结果”子页的任务标签页里。这里保留同名的控件引用
        # （指向当前标签页的进度控件），其它代码和测试仍可沿用。
        self.copy_phase_label = QLabel("等待开始")
        self.copy_phase_label.setObjectName("CopyPhaseLabel")
        self.copy_phase_label.hide()
        self.copy_counters_label = StableLabel("")
        self.copy_counters_label.hide()
        self.copy_current_label = StableLabel("")
        self.copy_current_label.hide()
        self.copy_speed_label = StableLabel("")
        self.copy_speed_label.hide()
        self.copy_progress_bar = QProgressBar()
        self.copy_progress_bar.hide()
        self.copy_scan_phase_label = QLabel("等待扫描")
        self.copy_scan_phase_label.hide()
        self.copy_scan_counters_label = StableLabel("")
        self.copy_scan_counters_label.hide()
        self.copy_scan_progress_bar = QProgressBar()
        self.copy_scan_progress_bar.hide()
        self.copy_file_phase_label = QLabel("单个文件")
        self.copy_file_phase_label.hide()
        self.copy_file_counters_label = StableLabel("")
        self.copy_file_counters_label.hide()
        self.copy_file_progress_bar = QProgressBar()
        self.copy_file_progress_bar.hide()
        for widget in (
            self.copy_phase_label,
            self.copy_counters_label,
            self.copy_current_label,
            self.copy_speed_label,
            self.copy_progress_bar,
            self.copy_scan_phase_label,
            self.copy_scan_counters_label,
            self.copy_scan_progress_bar,
            self.copy_file_phase_label,
            self.copy_file_counters_label,
            self.copy_file_progress_bar,
        ):
            widget.setParent(page.content)

        footer_hint = WrapLabel(
            "可以同时运行多个复制任务；每个任务在“复制结果”子页单独占一个标签页，"
            "关闭标签页即可停止，定时复制任务会标记来源为“定时任务”。"
        )
        footer_hint.setObjectName("HintLabel")
        right_layout.addWidget(footer_hint)
        right_layout.addStretch(1)
        return page

    def _build_copy_results_tab(self) -> QWidget:
        page = PlainPage()
        # 水平方向用 Expanding：Preferred 会让内容区缩成“最窄”尺寸，
        # 于是标签页高度被算成几百像素、进度区和列表反而被压扁。
        page.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        layout = page.layout

        # 顶部不再留一整行：筛选按钮并进标签栏右上角，标签上方不再空一条。
        # 筛选同样收进按钮，每个任务标签页里都能用。
        self.copy_result_filter_bar = ResultFilterBar(
            show_folder=False, show_kind=False, compact=True
        )
        self.copy_result_filter_bar.changed.connect(self._apply_copy_result_filter)
        self._copy_result_filters: dict = {}
        self.copy_result_filter_button = FilterMenuButton(
            "筛选", summary="文件名、状态、后缀、大小与完成时间"
        )
        self.copy_result_filter_button.set_body(self.copy_result_filter_bar)
        self.copy_result_filter_bar.clear_button.clicked.connect(
            self.copy_result_filter_button.close_popup
        )

        # 每个复制任务一个标签页；定时复制任务同样在运行时出现，并带“定时任务”标识。
        # 没有任务时不放任何“占位标签页”：空状态只用下面这段提示文字表示，
        # 否则标签栏上会多出一个空白的、可点击的标签。
        self.copy_results_tabs = RunTabs(
            close_tip="关闭这个标签页会停止对应的复制任务",
            on_close=self._on_copy_tab_closed,
        )
        self.copy_results_tabs.close_requested = self._on_copy_tab_close_requested
        # 筛选按钮与“停止当前 / 清除已结束”同处标签栏右上角，省掉整行空白。
        self.copy_results_tabs.add_corner_widget(self.copy_result_filter_button)
        # 没有任务时隐藏标签栏；不再放透明占位层（它会挡住控件调试的点击）。
        self.copy_results_tabs.tabBar().setVisible(False)
        layout.addWidget(self.copy_results_tabs, 1)

        # 每个任务标签页内已有“打开目标文件夹”，这里不再重复放一个。
        self.copy_result_open_button = QPushButton("打开目标文件夹")
        self.copy_result_open_button.clicked.connect(self._open_copy_result_target)
        self.copy_result_open_button.setVisible(False)
        # Fixed single-line hint: changing text must not resize the table.
        self.copy_log_hint = StableLabel(
            "复制开始后，每个任务标签页里会显示每个文件的处理结果。"
        )
        self.copy_log_hint.setObjectName("HintLabel")
        layout.addWidget(self.copy_log_hint)

        self.copy_results_tabs.currentChanged.connect(self._on_copy_tab_changed)
        self.copy_results_tabs.stop_button.clicked.connect(self._stop_current_copy_run)
        self.copy_results_tabs.clear_button.clicked.connect(
            self._clear_finished_copy_runs
        )
        # currentChanged 在没有任何任务标签页时也会回落到占位页，
        # 这里只做同步，不用它判断“有没有任务在跑”。
        self.copy_results_tabs.currentChanged.connect(self._sync_run_flags)
        self._set_copy_running(False)
        self._update_copy_tab_tools()
        # 没有复制任务时收起标签栏与最小高度，不在页面上留一块空白。
        self.copy_results_tabs.update_empty_overlay()
        return page
    def _build_copy_runs_tab(self) -> QWidget:
        page = PlainPage()
        layout = page.layout

        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel("复制记录")
        title.setObjectName("PanelTitle")
        self.copy_runs_count_badge = QLabel("0 条")
        self.copy_runs_count_badge.setObjectName("CountBadge")
        header.addWidget(title)
        header.addWidget(self.copy_runs_count_badge)
        header.addStretch(1)
        # 筛选同样收进按钮：任务名/目标、来源、状态、后缀、大小、完成时间。
        self.copy_run_filter_bar = ResultFilterBar(
            show_folder=False,
            show_kind=False,
            compact=True,
            show_search=True,
        )
        self.copy_run_source_combo = self.copy_run_filter_bar.search_combo
        self.copy_run_source_combo.setToolTip("按复制记录来源筛选：手动复制或定时任务")
        self.copy_run_filter_bar.text_edit.setPlaceholderText("筛选任务名或目标目录")
        self.copy_run_filter_bar.changed.connect(self._on_copy_run_filter_changed)
        self.copy_run_filter_button = FilterMenuButton(
            "筛选", summary="任务名、来源、状态、后缀、大小与完成时间"
        )
        self.copy_run_filter_button.set_body(self.copy_run_filter_bar)
        self.copy_run_filter_bar.clear_button.clicked.connect(
            self.copy_run_filter_button.close_popup
        )
        header.addWidget(self.copy_run_filter_button)
        layout.addLayout(header)

        self.copy_history_table = QTableWidget(0, 6)
        self.copy_history_table.setObjectName("CopyHistoryTable")
        self.copy_history_table.setHorizontalHeaderLabels(
            ("时间", "任务", "方式", "结果", "状态", "目标")
        )
        self.copy_history_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.copy_history_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.copy_history_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.copy_history_table.setAlternatingRowColors(True)
        self.copy_history_table.setShowGrid(False)
        self.copy_history_table.verticalHeader().setVisible(False)
        self.copy_history_table.verticalHeader().setDefaultSectionSize(28)
        self.copy_history_table.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        history_header = self.copy_history_table.horizontalHeader()
        history_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        history_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        history_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        history_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        history_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        history_header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.copy_history_table.setColumnWidth(0, 138)
        self.copy_history_table.setColumnWidth(1, 150)
        self.copy_history_table.setColumnWidth(2, 120)
        self.copy_history_table.setColumnWidth(3, 150)
        self.copy_history_table.setColumnWidth(4, 76)
        # 任务名（第 1 列）完整显示；列表至少 400px，只上下滑动。
        configure_table_list(self.copy_history_table, name_columns=(1,))
        self.copy_history_table.itemSelectionChanged.connect(
            self._update_copy_run_actions
        )
        self.copy_history_table.doubleClicked.connect(
            self._open_selected_copy_run
        )
        enable_kinetic_scrolling(self.copy_history_table)
        layout.addWidget(self.copy_history_table, 1)

        history_buttons = QHBoxLayout()
        history_buttons.setSpacing(6)
        self.copy_run_open_button = QPushButton("打开目标")
        self.copy_run_open_button.clicked.connect(self._open_selected_copy_run)
        self.copy_run_delete_button = QPushButton("删除选中")
        self.copy_run_delete_button.setObjectName("DangerButton")
        self.copy_run_delete_button.clicked.connect(self._delete_selected_copy_run)
        self.copy_runs_clear_button = QPushButton("清空记录")
        self.copy_runs_clear_button.setObjectName("DangerButton")
        self.copy_runs_clear_button.clicked.connect(self._clear_copy_runs)
        history_buttons.addWidget(self.copy_run_open_button)
        history_buttons.addWidget(self.copy_run_delete_button)
        history_buttons.addWidget(self.copy_runs_clear_button)
        history_buttons.addStretch(1)
        layout.addLayout(history_buttons)
        return page

    def _open_selected_copy_result(self, _index=None) -> None:
        table = getattr(self, "copy_log_table", None)
        if table is None:
            return
        row = table.currentRow()
        if row < 0:
            return
        item = table.item(row, 2)
        if item is None:
            return
        target = item.text()
        folder = os.path.dirname(target) if target else ""
        if folder and os.path.isdir(folder):
            self._open_path(folder, "无法打开目标文件夹")
        else:
            self._open_path(
                self.copy_destination_edit.text().strip(),
                "无法打开目标文件夹",
            )

    def _open_copy_result_target(self) -> None:
        run = self._current_copy_run()
        if run is not None and run.table is not None and run.table.currentRow() >= 0:
            self._open_selected_copy_result()
            return
        options = run.payload.get("options") if run is not None else None
        destination = (
            options.destination
            if options is not None
            else self.copy_destination_edit.text().strip()
        )
        self._open_path(destination, "无法打开目标文件夹")

    def _on_copy_tab_changed(self, _index: int) -> None:
        run = self._runs.get(self.copy_results_tabs.current_key())
        if run is not None:
            self._bind_current_copy_run(run)
        self._update_copy_tab_tools()
        # 运行页（PlainPage）带 400px 日志表：切换标签后让外层页面重新按
        # 内容高度排版，否则新页面会被上一次的视口高度压扁。
        self._relayout_pages()

    def _relayout_pages(self) -> None:
        """让外层可滚动页面按内层内容重新计算高度。"""

        for page in (self.results_page, self.copy_results_tab):
            if page is None:
                continue
            page.updateGeometry()
        for stack in (getattr(self, "search_stack", None), getattr(self, "copy_stack", None)):
            if stack is not None:
                stack.updateGeometry()

    def _bind_current_copy_run(self, run: TaskRun) -> None:
        page = run.page
        if page is None:
            return
        self.copy_log_table = page.property("log_table")
        self.copy_log_hint = page.property("log_hint")
        self.copy_phase_label = page.property("phase_label")
        self.copy_counters_label = page.property("counters_label")
        self.copy_progress_bar = page.property("progress_bar")
        self.copy_scan_phase_label = page.property("scan_phase_label")
        self.copy_scan_counters_label = page.property("scan_counters_label")
        self.copy_scan_progress_bar = page.property("scan_progress_bar")
        self.copy_file_phase_label = page.property("file_phase_label")
        self.copy_file_counters_label = page.property("file_counters_label")
        self.copy_file_progress_bar = page.property("file_progress_bar")
        self.copy_current_label = page.property("current_label")
        self.copy_speed_label = page.property("speed_label")
        self._copy_result_rows = page.property("rows") or []
        self._copy_log_rows = (
            self.copy_log_table.rowCount() if self.copy_log_table is not None else 0
        )
        self._apply_copy_result_filter()

    def _stop_current_copy_run(self) -> None:
        key = self.copy_results_tabs.current_key()
        if key:
            self._close_run(key)

    def _clear_finished_copy_runs(self) -> None:
        for run in [
            item
            for item in self._runs.values()
            if item.kind == "copy" and not item.active
        ]:
            self._remove_run(run.key)

    # ------------------------------------------------------------- copying ---
    def _on_copy_mode_changed(self) -> None:
        key = self.copy_mode_combo.currentData() or "mirror"
        self.copy_mode_hint.setText(COPY_MODE_HINTS.get(key, ""))

    def _choose_copy_source(self) -> None:
        start = self.copy_source_edit.text().strip() or str(Path.home())
        selected = QFileDialog.getExistingDirectory(self, "选择源文件夹", start)
        if selected:
            self.copy_source_edit.setText(os.path.normpath(selected))

    def _choose_copy_destination(self) -> None:
        start = (
            self.copy_destination_edit.text().strip()
            or self.copy_source_edit.text().strip()
            or str(Path.home())
        )
        selected = QFileDialog.getExistingDirectory(self, "选择目标文件夹", start)
        if selected:
            self.copy_destination_edit.setText(os.path.normpath(selected))

    def _copy_options_from_form(self) -> CopyOptions:
        return CopyOptions(
            source=self.copy_source_edit.text().strip(),
            destination=self.copy_destination_edit.text().strip(),
            mode=self.copy_mode_combo.currentData() or "mirror",
            filename_filters=parse_filter_text(self.copy_name_filters_edit.text()),
            suffix_filters=parse_filter_text(self.copy_suffix_filters_edit.text()),
            skip_hidden=self.copy_skip_hidden_checkbox.isChecked(),
        )

    def _copy_task_name(self, options: CopyOptions) -> str:
        name = " ".join(self.copy_task_name_edit.text().split()).strip()
        if name:
            return name
        return os.path.basename(options.source.rstrip("\\/")) or "未命名任务"

    def _refresh_copy_tasks(self, select_id: int | None = None) -> None:
        try:
            tasks = self.database.list_copy_tasks()
        except Exception as exc:
            self._show_error("读取复制任务失败", str(exc))
            return
        self._copy_tasks = {task.id: task for task in tasks}
        scheduled = sum(1 for task in tasks if task.schedule_enabled)
        if hasattr(self, "copy_count_badge"):
            self.copy_count_badge.setText(
                f"{len(tasks)} 个复制任务 · 定时 {scheduled} 个"
            )
        if hasattr(self, "copy_schedule_badge"):
            self.copy_schedule_badge.setText(f"{len(tasks)} 个任务")
        self._update_schedule_badge()
        if not hasattr(self, "copy_task_table"):
            return
        if select_id is None:
            selected = self._selected_copy_task()
            select_id = selected.id if selected is not None else None
        table = self.copy_task_table
        table.blockSignals(True)
        table.setRowCount(0)
        target_row: int | None = None
        visible_count = 0
        for task in tasks:
            if not self._schedule_task_visible(task.schedule_enabled):
                continue
            visible_count += 1
            row = table.rowCount()
            table.insertRow(row)
            title = task.name + ("" if task.schedule_enabled else "（已停用）")
            name_item = QTableWidgetItem(title)
            name_item.setData(Qt.ItemDataRole.UserRole, task.id)
            name_item.setToolTip(
                f"任务：{task.name}\n"
                f"源：{task.source}\n目标：{task.destination}\n"
                f"方式：{COPY_MODE_LABELS.get(task.mode, task.mode)}\n"
                f"筛选：{', '.join(task.filename_filters) or '全部文件名'}"
                f" · {', '.join(task.suffix_filters) or '全部后缀'}\n"
                f"定时："
                + (
                    f"每 {task.interval_minutes} 分钟，开始 "
                    f"{display_datetime(task.start_at) if task.start_at else '立即'}"
                    if task.schedule_enabled
                    else "未启用"
                )
                + "\n"
                f"上次运行：{display_datetime(task.last_run_at) if task.last_run_at else '尚未运行'}\n"
                f"上次状态：{task.last_status or '无'}"
            )
            source_item = QTableWidgetItem(task.source)
            source_item.setToolTip(task.source)
            dest_item = QTableWidgetItem(task.destination)
            dest_item.setToolTip(task.destination)
            mode_item = QTableWidgetItem(
                COPY_MODE_LABELS.get(task.mode, task.mode)
            )
            interval_item = QTableWidgetItem(f"{task.interval_minutes} 分钟")
            interval_item.setTextAlignment(
                Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
            )
            if task.start_at:
                start_text = display_datetime(task.start_at)
                try:
                    start_moment = datetime.fromisoformat(task.start_at)
                    if start_moment.tzinfo is None:
                        start_moment = start_moment.astimezone()
                    if start_moment > datetime.now().astimezone():
                        start_text += "（待开始）"
                except (TypeError, ValueError):
                    pass
            else:
                start_text = "立即"
            start_item = QTableWidgetItem(start_text)
            start_item.setTextAlignment(
                Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
            )
            last_item = QTableWidgetItem(
                display_datetime(task.last_run_at) if task.last_run_at else "尚未运行"
            )
            if task.schedule_enabled:
                status_text = task.last_status or "等待首次执行"
                color = "#15803D"
            else:
                status_text = "已停用" + (
                    f" · {task.last_status}" if task.last_status else ""
                )
                color = "#94A3B8"
            status_item = QTableWidgetItem(status_text)
            status_item.setForeground(QColor(color))
            for column, item in enumerate(
                (
                    name_item,
                    source_item,
                    dest_item,
                    mode_item,
                    interval_item,
                    start_item,
                    last_item,
                    status_item,
                )
            ):
                table.setItem(row, column, item)
            if select_id == task.id:
                target_row = row
        table.blockSignals(False)
        if target_row is not None:
            table.selectRow(target_row)
        elif table.rowCount() and table.currentRow() < 0:
            table.selectRow(0)
        if hasattr(self, "copy_task_stack"):
            # 同上：空仓时也显示表格，不再切到没有文字的占位页。
            self.copy_task_stack.setCurrentWidget(self.copy_task_table)
        self._update_copy_task_buttons()

    def _update_schedule_badge(self) -> None:
        if not hasattr(self, "schedule_count_badge"):
            return
        self.schedule_count_badge.setText(
            f"搜索 {len(getattr(self, '_scheduled_tasks', {}))} · "
            f"复制 {len(getattr(self, '_copy_tasks', {}))}"
        )

    def _selected_copy_task(self) -> CopyTaskRecord | None:
        if not hasattr(self, "copy_task_table"):
            return None
        row = self.copy_task_table.currentRow()
        if row < 0:
            return None
        item = self.copy_task_table.item(row, 0)
        if item is None:
            return None
        try:
            return self._copy_tasks.get(int(item.data(Qt.ItemDataRole.UserRole)))
        except (TypeError, ValueError):
            return None

    def _update_copy_task_buttons(self) -> None:
        if not hasattr(self, "copy_task_edit_button"):
            return
        busy = self._copy_worker is not None
        task = self._selected_copy_task()
        has_task = task is not None
        self.copy_task_new_button.setEnabled(not busy)
        for button in (
            self.copy_task_edit_button,
            self.copy_task_toggle_button,
            self.copy_task_delete_button,
            self.copy_task_run_button,
        ):
            button.setEnabled(has_task and not busy)
        if task is not None:
            self.copy_task_toggle_button.setText(
                "停用" if task.schedule_enabled else "启用"
            )
        else:
            self.copy_task_toggle_button.setText("停用")

    def _on_copy_task_double_clicked(self, _index) -> None:
        self._on_copy_task_run()

    def _on_copy_task_new(self) -> None:
        dialog = CopyTaskDialog(
            self,
            options=self._copy_options_from_form(),
            name=" ".join(self.copy_task_name_edit.text().split()).strip(),
        )
        self._save_copy_task_dialog(dialog)

    def _add_copy_task_from_form(self) -> None:
        options = self._copy_options_from_form()
        dialog = CopyTaskDialog(
            self,
            options=options,
            name=self._copy_task_name(options)
            if options.source.strip()
            else "",
        )
        self._save_copy_task_dialog(dialog)

    def _save_copy_task_dialog(self, dialog: CopyTaskDialog) -> None:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dialog.values()
        try:
            task_id = self.database.create_copy_task(
                values["name"],
                values["options"],
                schedule_enabled=values["enabled"],
                interval_minutes=values["interval_minutes"],
                start_at=values["start_at"],
            )
        except Exception as exc:
            self._show_error("创建复制任务失败", str(exc))
            return
        self._refresh_copy_tasks(select_id=task_id)
        self._show_tab("schedule")
        start_text = (
            f"，首次执行时间 {display_datetime(values['start_at'])}"
            if values["start_at"]
            else "，立即生效"
        )
        self.status_label.setText(
            f"已创建复制任务「{values['name']}」，每 "
            f"{values['interval_minutes']} 分钟执行{start_text}。"
        )

    def _on_copy_task_edit(self) -> None:
        task = self._selected_copy_task()
        if task is None:
            return
        dialog = CopyTaskDialog(self, task=task)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dialog.values()
        try:
            self.database.update_copy_task(
                task.id,
                values["name"],
                values["options"],
                schedule_enabled=values["enabled"],
                interval_minutes=values["interval_minutes"],
                start_at=values["start_at"],
            )
        except Exception as exc:
            self._show_error("保存复制任务失败", str(exc))
            return
        self._refresh_copy_tasks(select_id=task.id)
        self.status_label.setText(f"复制任务「{values['name']}」已保存。")

    def _on_copy_task_toggle(self) -> None:
        task = self._selected_copy_task()
        if task is None:
            return
        try:
            self.database.update_copy_task(
                task.id,
                task.name,
                task.options(),
                schedule_enabled=not task.schedule_enabled,
                interval_minutes=task.interval_minutes,
                start_at=task.start_at,
            )
        except Exception as exc:
            self._show_error("修改复制任务失败", str(exc))
            return
        self._refresh_copy_tasks(select_id=task.id)
        self.status_label.setText(
            "复制任务已启用。" if not task.schedule_enabled else "复制任务已停用。"
        )

    def _on_copy_task_delete(self) -> None:
        task = self._selected_copy_task()
        if task is None:
            return
        text = (
            f"确定删除复制任务「{_shorten(task.name, 50)}」吗？\n\n"
            f"源：{_shorten_middle(task.source, 70)}\n"
            f"目标：{_shorten_middle(task.destination, 70)}\n\n"
            "已经复制的文件和复制记录不会被删除。"
        )
        if not self._confirm("删除复制任务", text, "删除任务"):
            return
        try:
            self.database.delete_copy_task(task.id)
        except Exception as exc:
            self._show_error("删除复制任务失败", str(exc))
            return
        self._refresh_copy_tasks()
        self.status_label.setText("复制任务已删除。")

    def _on_copy_task_run(self) -> None:
        task = self._selected_copy_task()
        if task is None:
            self._show_warning("无法执行复制", "请先在“定时任务 → 复制任务”中选择一个任务。")
            return
        self._load_copy_task_into_form(task)
        self._show_tab("copy")
        self._start_copy(task)

    def _load_copy_task_into_form(self, task: CopyTaskRecord) -> None:
        self.copy_task_name_edit.setText(task.name)
        self.copy_source_edit.setText(task.source)
        self.copy_destination_edit.setText(task.destination)
        mode_index = self.copy_mode_combo.findData(task.mode)
        if mode_index >= 0:
            self.copy_mode_combo.setCurrentIndex(mode_index)
        self.copy_name_filters_edit.setText(", ".join(task.filename_filters))
        self.copy_suffix_filters_edit.setText(", ".join(task.suffix_filters))
        self.copy_skip_hidden_checkbox.setChecked(task.skip_hidden)

    def _set_copy_running(self, running: bool) -> None:
        # 复制参数不再因为某个任务运行而锁定：可以随时再开一个复制任务。
        if not hasattr(self, "copy_source_edit"):
            return
        for widget in (
            self.copy_source_edit,
            self.copy_source_browse_button,
            self.copy_destination_edit,
            self.copy_destination_browse_button,
            self.copy_task_name_edit,
            self.copy_mode_combo,
            self.copy_name_filters_edit,
            self.copy_suffix_filters_edit,
            self.copy_skip_hidden_checkbox,
        ):
            widget.setEnabled(True)
        self.copy_start_button.setEnabled(True)
        self.copy_add_schedule_button.setEnabled(True)
        active = any(
            item.kind == "copy" and item.active for item in self._runs.values()
        )
        self.copy_stop_button.setEnabled(active)
        self.copy_pause_button.setEnabled(active)
        self.copy_pause_button.setText("暂停")
        self._update_copy_task_buttons()

    def _start_copy(
        self,
        task: CopyTaskRecord | None = None,
        *,
        automated: bool = False,
    ) -> None:
        if isinstance(task, bool):
            # Guard against a Qt signal's checked flag arriving as ``task``.
            task = None
        # 同一个定时复制任务不重复启动；手动复制可以同时开多个。
        if automated and task is not None:
            existing = self._find_task_run(task.id)
            if existing is not None and existing.active:
                return
        if task is not None:
            options = task.options()
            task_id = task.id
            task_name = task.name
        else:
            try:
                options = self._copy_options_from_form()
            except CopyError as exc:
                self._show_warning("无法开始复制", str(exc))
                return
            task_id = None
            task_name = self._copy_task_name(options)
        try:
            validate_copy_options(options)
        except CopyError as exc:
            if automated and task is not None:
                self._mark_copy_task_failure(task, str(exc))
            else:
                self._show_warning("无法开始复制", str(exc))
                self.copy_source_edit.setFocus()
            return

        title, tooltip = describe_copy_settings(options, automated=automated)
        run = self._register_run(
            TaskRun(
                key=self._new_run_key("copy", automated=automated),
                kind="copy",
                automated=automated,
                title=title,
                created_at=time.time(),
                detail=tooltip,
                task_id=task_id,
                payload={
                    "options": options,
                    "task_name": task_name,
                    "task": task if automated else None,
                },
            )
        )
        run.plan["active"] = True
        self._run_page(run)
        self._bind_current_copy_run(run)
        prefix = "定时复制任务" if automated else "复制任务"
        self.status_label.setText(f"正在准备{prefix}「{task_name}」...")
        self.notice_bar.setVisible(False)
        if not automated:
            self._show_tab("copy_results")
        self._execute_copy_run(run)
        self._set_copy_running(True)

    def _mark_copy_task_failure(
        self, task: CopyTaskRecord, message: str
    ) -> None:
        stamp = now_iso()
        try:
            self.database.mark_copy_task_run(
                task.id,
                run_at=stamp,
                status=f"失败：{_shorten(message, 60)}",
                copied_count=0,
                failed_count=0,
            )
            # 失败也要在“记录 → 复制记录”里留下一条定时任务来源的记录。
            self.database.add_copy_task_failure_run(
                task, run_at=stamp, message=message
            )
        except Exception:
            pass
        self.status_label.setText(f"定时复制任务「{task.name}」执行失败：{message}")
        self._refresh_copy_tasks(select_id=task.id)
        self._refresh_copy_runs()

    def _toggle_copy_pause(self) -> None:
        run = self._current_copy_run()
        self._toggle_run_pause(run.key if run is not None else "")

    def _toggle_run_pause(self, key: str) -> None:
        run = self._runs.get(key)
        if run is None or not run.active or run.worker is None:
            return
        worker = run.worker
        page = run.page
        button = page.property("pause_button") if page is not None else None
        phase_label = page.property("phase_label") if page is not None else None
        if worker.is_paused():
            worker.resume()
            if button is not None:
                button.setText("暂停")
            if isinstance(phase_label, QLabel):
                phase_label.setText("正在复制")
            self.status_label.setText(f"「{run.title}」已继续。")
        else:
            worker.pause()
            if button is not None:
                button.setText("继续")
            if isinstance(phase_label, QLabel):
                phase_label.setText("已暂停")
            self.status_label.setText(f"「{run.title}」已暂停；点击“继续”恢复。")

    def _stop_copy(self) -> None:
        run = self._current_copy_run()
        if run is None or not run.active:
            return
        self._close_run(run.key)

    def _on_copy_plan(self, plan: CopyPlan) -> None:
        run = self._running_for(self.sender())
        if run is None or run.page is None:
            return
        bar = run.page.property("progress_bar")
        if bar is not None:
            bar.setRange(0, 100)
            bar.setValue(0)
        counters = run.page.property("counters_label")
        if counters is not None:
            counters.setText(
                f"匹配 {plan.total_files} 个文件 · 将复制 {plan.copy_files} 个 · "
                f"跳过 {plan.skipped_files} 个 · 共 {format_size(plan.copy_bytes)}"
            )
        self._set_copy_page_label(
            run.page, "log_hint",
            f"共匹配 {plan.total_files} 个文件，"
            f"计划复制 {plan.copy_files} 个、跳过 {plan.skipped_files} 个。",
        )
        self.status_label.setText(
            f"「{run.title}」扫描完成：匹配 {plan.total_files} 个文件，"
            f"开始复制 {plan.copy_files} 个。"
        )

    def _on_copy_progress(self, payload: dict) -> None:
        run = self._running_for(self.sender())
        if run is None or run.page is None:
            return
        page = run.page
        phase = payload.get("phase", "copying")
        counters_text = (
            f"文件夹 {int(payload.get('dirs', 0)):,} · "
            f"文件 {int(payload.get('files', 0)):,} · "
            f"匹配 {int(payload.get('matched', 0)):,}"
        )
        if phase == "scanning":
            bar = page.property("progress_bar")
            if bar is not None:
                bar.setRange(0, 0)
            self._set_copy_page_label(page, "phase_label", "正在扫描源文件夹")
            self._set_copy_page_label(page, "counters_label", counters_text)
            # 第一段进度：扫描源文件夹。
            self._set_copy_page_label(page, "scan_phase_label", "正在扫描源文件夹")
            self._set_copy_page_label(page, "scan_counters_label", counters_text)
            scan_bar = page.property("scan_progress_bar")
            if scan_bar is not None:
                scan_bar.setRange(0, 0)
            return
        bar = page.property("progress_bar")
        percent = float(payload.get("percent", 0.0))
        if bar is not None:
            bar.setRange(0, 100)
            bar.setValue(max(0, min(100, int(percent))))
        current = str(payload.get("current", ""))
        # 单文件进度条：当前文件的字节进度。复制结束（没有当前文件）时把
        # 计数清空，进度条由 _on_copy_finished 收尾。
        file_bar = page.property("file_progress_bar")
        file_size = int(payload.get("file_size", 0))
        file_done = int(payload.get("file_done", 0))
        file_percent = float(payload.get("file_percent", 0.0))
        if file_bar is not None:
            if file_size and current:
                file_bar.setRange(0, 100)
                file_bar.setValue(max(0, min(100, int(file_percent))))
            elif current:
                # 0 字节文件：没有字节进度可显示。
                file_bar.setRange(0, 100)
                file_bar.setValue(0)
            else:
                file_bar.setRange(0, 100)
                file_bar.setValue(100)
        self._set_copy_page_label(
            page,
            "file_counters_label",
            (
                f"{format_size(file_done)} / {format_size(file_size)} · "
                f"{int(file_percent)}%"
                if file_size and current
                else ("0 字节" if current else "")
            ),
        )
        paused = run.worker is not None and run.worker.is_paused()
        self._set_copy_page_label(
            page, "phase_label", "已暂停" if paused else "正在复制"
        )
        self._set_copy_page_label(
            page,
            "counters_label",
            f"已处理 {int(payload.get('done_files', 0)):,} / "
            f"{int(payload.get('total_files', 0)):,} · "
            f"成功 {int(payload.get('copied', 0)):,} · "
            f"跳过 {int(payload.get('skipped', 0)):,} · "
            f"失败 {int(payload.get('failed', 0)):,}",
        )
        scan_bar = page.property("scan_progress_bar")
        if scan_bar is not None:
            self._set_copy_page_label(page, "scan_phase_label", "扫描完成")
            scan_bar.setRange(0, 100)
            scan_bar.setValue(100)
            self._set_copy_page_label(
                page,
                "scan_counters_label",
                f"共 {int(payload.get('total_files', 0)):,} 个文件 · "
                f"{format_size(int(payload.get('total_bytes', 0)))}",
            )
        current_label = page.property("current_label")
        if current_label is not None:
            current_label.setText(
                _shorten_middle(current, 100) if current else ""
            )
            current_label.setToolTip(current)
        speed = float(payload.get("speed", 0.0))
        done_bytes = int(payload.get("done_bytes", 0))
        total_bytes = int(payload.get("total_bytes", 0))
        self._set_copy_page_label(
            page,
            "speed_label",
            f"{format_size(done_bytes)} / {format_size(total_bytes)}"
            + (f" · {format_size(int(speed))}/秒" if speed > 0 else ""),
        )
        # 标签标题同时显示进度，多任务并行时一眼看出各自进度。
        label = f"{'定时 ' if run.automated else ''}{_shorten(run.title, 26)}"
        if paused:
            label += " · 已暂停"
        else:
            label += f" · {int(percent)}%"
        self.copy_results_tabs.set_title(run.key, label, run.detail)

    def _on_copy_file_result(self, result: CopyFileResult) -> None:
        run = self._running_for(self.sender())
        if run is None or run.page is None:
            return
        page = run.page
        table = page.property("log_table")
        if table is None:
            return
        rows = page.property("rows")
        rows = rows if isinstance(rows, list) else []
        page.setProperty("rows", rows)
        if table.rowCount() >= 2000:
            self._set_copy_page_label(
                page,
                "log_hint",
                "本次文件较多，日志只显示前 2,000 条；复制记录仍会完整统计。",
            )
            return
        row = table.rowCount()
        table.insertRow(row)
        status_text = {
            "copied": "成功",
            "skipped": "跳过",
            "failed": "失败",
        }.get(result.status, result.status)
        color = {
            "copied": "#15803D",
            "skipped": "#64748B",
            "failed": "#B91C1C",
        }.get(result.status, "#334155")
        status_item = QTableWidgetItem(status_text)
        status_item.setForeground(QColor(color))
        status_item.setTextAlignment(
            Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
        )
        file_item = QTableWidgetItem(os.path.basename(result.source))
        file_item.setToolTip(result.source)
        dest_item = QTableWidgetItem(result.destination)
        dest_item.setToolTip(result.destination)
        message_item = QTableWidgetItem(result.message)
        message_item.setToolTip(result.message)
        if result.size:
            size_text = format_size(result.size)
            # 没有附加说明时不要留下一个孤零零的“· 1.5 MB”。
            message_item.setText(
                f"{result.message} · {size_text}" if result.message else size_text
            )
        for column, item in enumerate(
            (status_item, file_item, dest_item, message_item)
        ):
            table.setItem(row, column, item)
        try:
            mtime = os.path.getmtime(result.destination)
        except OSError:
            mtime = 0.0
        rows.append(
            {
                "path": result.destination,
                "name": os.path.basename(result.source),
                "size": int(result.size),
                "mtime": mtime,
            }
        )
        # property() 取回来的是列表副本，追加后要写回去，筛选用到的
        # 路径 / 大小 / 修改时间才会跟着更新。
        page.setProperty("rows", rows)
        self._set_copy_page_label(
            page, "log_hint", f"本次 {table.rowCount():,} 个文件"
        )
        table.scrollToBottom()

    def _on_copy_finished(self, summary: CopySummary) -> None:
        run = self._running_for(self.sender())
        self._copy_last_summary = summary
        status_code = (
            "canceled"
            if summary.canceled
            else ("partial" if summary.failed_files else "completed")
        )
        status_text = format_copy_status(status_code)
        try:
            self.database.add_copy_run(
                task_id=summary.task_id,
                task_name=summary.task_name,
                options=summary.options,
                started_at=summary.started_at,
                finished_at=summary.finished_at,
                status=status_code,
                copied_count=summary.copied_files,
                skipped_count=summary.skipped_files,
                failed_count=summary.failed_files,
                total_files=summary.total_files,
                total_bytes=summary.total_bytes,
                copied_bytes=summary.copied_bytes,
                message=summary.message,
                source=(
                    SOURCE_SCHEDULE if summary.automated else SOURCE_MANUAL
                ),
            )
            if summary.task_id is not None:
                self.database.mark_copy_task_run(
                    summary.task_id,
                    run_at=summary.finished_at,
                    status=status_text,
                    copied_count=summary.copied_files,
                    failed_count=summary.failed_files,
                )
        except Exception:
            pass
        self._write_copy_log(summary)
        if run is None:
            # 标签页已经关闭：记录照常保存，界面不需要再更新。
            self._refresh_copy_runs()
            self._refresh_copy_tasks()
            return
        run.plan["terminal"] = True
        self._refresh_copy_runs()
        self._refresh_copy_tasks(
            select_id=None if run.automated else summary.task_id
        )
        page = run.page
        if page is not None:
            bar = page.property("progress_bar")
            if bar is not None:
                bar.setRange(0, 100)
                bar.setValue(100 if not summary.canceled else 0)
            self._set_copy_page_label(
                page,
                "phase_label",
                "已停止" if summary.canceled else (
                    "部分完成" if summary.failed_files else "复制完成"
                ),
            )
            self._set_copy_page_label(
                page,
                "counters_label",
                f"成功 {summary.copied_files:,} · 跳过 {summary.skipped_files:,} · "
                f"失败 {summary.failed_files:,} · 共 {format_size(summary.copied_bytes)}",
            )
            self._set_copy_page_label(page, "current_label", "")
            self._set_copy_page_label(
                page, "speed_label", f"用时 {summary.duration_text}"
            )
            file_bar = page.property("file_progress_bar")
            if file_bar is not None:
                file_bar.setRange(0, 100)
                file_bar.setValue(100 if not summary.canceled else 0)
            self._set_copy_page_label(page, "file_counters_label", "")
            self._set_copy_page_label(
                page,
                "log_hint",
                f"复制结束：成功 {summary.copied_files} 个，"
                f"跳过 {summary.skipped_files} 个，失败 {summary.failed_files} 个；"
                "复制记录已保存。",
            )
            badge = page.property("run_badge")
            if isinstance(badge, QLabel):
                badge.setText(
                    f"成功 {summary.copied_files:,} · 跳过 {summary.skipped_files:,} · "
                    f"失败 {summary.failed_files:,}"
                )
        label = f"{'定时 ' if run.automated else ''}{_shorten(run.title, 26)}"
        label += f" · {status_text}"
        self.copy_results_tabs.set_title(run.key, label, run.detail)
        self.status_label.setText(
            f"复制任务「{summary.task_name}」{status_text}："
            f"成功 {summary.copied_files} 个，跳过 {summary.skipped_files} 个，"
            f"失败 {summary.failed_files} 个。"
        )
        # 任务完成后的结果不再弹出系统通知。结果数据已在上面照常入库、
        # 写入日志并更新标签页徽标，用户仍可在历史记录中手动查看。

    def _on_copy_failed(self, message: str) -> None:
        run = self._running_for(self.sender())
        task_id = run.task_id if run is not None else self._copy_running_task_id
        task = self._copy_tasks.get(task_id) if task_id is not None else None
        running = self._copy_tasks.get(task_id) if task_id is not None else None
        automated = bool(run is not None and run.automated)
        if run is not None:
            run.payload["failed"] = True
            run.plan["terminal"] = True
        if task is not None:
            self._mark_copy_task_failure(task, message)
        elif automated and running is not None:
            # 任务已被删除时也补一条失败记录，避免漏掉这次执行。
            try:
                self.database.add_copy_task_failure_run(
                    running, run_at=now_iso(), message=message
                )
                self._refresh_copy_runs()
            except Exception:
                pass
        if run is not None and run.page is not None:
            page = run.page
            bar = page.property("progress_bar")
            if bar is not None:
                bar.setRange(0, 100)
                bar.setValue(0)
            scan_bar = page.property("scan_progress_bar")
            if scan_bar is not None:
                scan_bar.setRange(0, 100)
                scan_bar.setValue(0)
            self._set_copy_page_label(page, "scan_phase_label", "扫描失败")
            self._set_copy_page_label(page, "phase_label", "复制失败")
            self._set_copy_page_label(page, "log_hint", message)
            badge = page.property("run_badge")
            if isinstance(badge, QLabel):
                badge.setText("失败")
            self.copy_results_tabs.set_title(
                run.key, f"{_shorten(run.title, 26)} · 失败", run.detail
            )
        self.status_label.setText("文件复制失败。")
        if not automated:
            self._show_error("文件复制失败", message)

    def _on_copy_thread_finished(self) -> None:
        worker = self.sender()
        run = self._run_for_worker(worker)
        if run is None:
            if worker is not None and worker.parent() is self:
                try:
                    worker.wait(5000)
                except Exception:
                    pass
                worker.deleteLater()
            return
        self._mark_run_done(run)
        if run.page is not None and not run.payload.get("failed"):
            self._set_copy_page_label(run.page, "log_hint", "复制已结束。")
        if run.closing:
            self._remove_run(run.key)
        self._set_copy_running(False)
        if worker is not None:
            try:
                worker.wait(5000)
            except Exception:
                pass
            worker.deleteLater()
        self._update_run_badges()

    def _update_copy_task_buttons(self) -> None:
        self._update_run_badges()

    def _write_copy_log(self, summary: CopySummary) -> None:
        try:
            path = self.database_path.parent / "copy.log"
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(
                    f"[{display_datetime(summary.finished_at)}] "
                    f"{summary.task_name} | {summary.options.source} -> "
                    f"{summary.options.destination} | "
                    f"{COPY_MODE_LABELS.get(summary.options.mode, summary.options.mode)} | "
                    f"成功 {summary.copied_files} 跳过 {summary.skipped_files} "
                    f"失败 {summary.failed_files} | {summary.message}\n"
                )
        except OSError:
            pass

    def _refresh_copy_runs(self, select_id: int | None = None) -> None:
        try:
            runs = self.database.list_copy_runs()
        except Exception as exc:
            self._notify_status(f"读取复制记录失败：{exc}")
            return
        self._copy_runs = {run.id: run for run in runs}
        if hasattr(self, "copy_runs_count_badge"):
            self.copy_runs_count_badge.setText(f"{len(runs)} 条")
        self._update_records_badge()
        if not hasattr(self, "copy_history_table"):
            return
        if select_id is None:
            selected = self._selected_copy_run()
            select_id = selected.id if selected is not None else None
        table = self.copy_history_table
        table.blockSignals(True)
        table.setRowCount(0)
        target_row: int | None = None
        for run in runs:
            row = table.rowCount()
            table.insertRow(row)
            time_item = QTableWidgetItem(display_datetime(run.finished_at))
            time_item.setData(Qt.ItemDataRole.UserRole, run.id)
            task_item = QTableWidgetItem(run.task_name or "临时任务")
            task_item.setToolTip(
                f"来源：{run.source_label}\n"
                f"源：{run.source}\n目标：{run.destination}\n"
                f"筛选：{', '.join(run.filename_filters) or '全部'}"
            )
            mode_item = QTableWidgetItem(
                COPY_MODE_LABELS.get(run.mode, run.mode)
            )
            result_item = QTableWidgetItem(run.result_text)
            status_item = QTableWidgetItem(
                format_copy_status(run.status)
                + (" · 定时" if run.is_schedule else "")
            )
            status_item.setForeground(
                QColor(
                    "#15803D"
                    if run.status == "completed"
                    else ("#B45309" if run.status == "partial" else "#64748B")
                )
            )
            dest_item = QTableWidgetItem(run.destination)
            dest_item.setToolTip(run.destination)
            for column, item in enumerate(
                (
                    time_item,
                    task_item,
                    mode_item,
                    result_item,
                    status_item,
                    dest_item,
                )
            ):
                table.setItem(row, column, item)
            if select_id == run.id:
                target_row = row
        table.blockSignals(False)
        self._apply_copy_run_filter(select_id=select_id)
        if table.currentRow() < 0 and table.rowCount():
            table.selectRow(0)
        self._update_copy_run_actions()

    def _on_copy_run_filter_changed(self) -> None:
        bar = getattr(self, "copy_run_filter_bar", None)
        self._copy_run_keyword = (bar.text_edit.text() if bar else "").strip()
        if hasattr(self, "copy_run_filter_button"):
            self.copy_run_filter_button.set_active(bool(bar and bar.is_active()))
        self._apply_copy_run_filter()

    def _apply_copy_run_filter(self, select_id: int | None = None) -> None:
        """复制记录筛选：复用大小/后缀/时间控件，只隐藏不匹配的行。"""

        bar = getattr(self, "copy_run_filter_bar", None)
        table = getattr(self, "copy_history_table", None)
        if bar is None or table is None:
            return
        values = bar.values()
        text = (values["text"] or "").strip().casefold()
        source = values.get("search", "all")
        status = values.get("status", "all")
        suffixes = tuple(item.lstrip(".") for item in values["suffixes"])
        size_mode = values["size_mode"]
        size_min = values["size_min"]
        size_max = values["size_max"]
        mtime_from = values["mtime_from"]
        mtime_to = values["mtime_to"]
        target_row: int | None = None
        table.blockSignals(True)
        for row in range(table.rowCount()):
            cell = table.item(row, 0)
            run = None
            if cell is not None:
                run = self._copy_runs.get(cell.data(Qt.ItemDataRole.UserRole))
            visible = run is not None
            if run is not None:
                if source == "schedule" and not run.is_schedule:
                    visible = False
                elif source == "manual" and run.is_schedule:
                    visible = False
                if visible and status != "all" and run.status != status:
                    visible = False
                if visible and text and text not in (
                    f"{run.task_name}\n{run.destination}\n{run.source}"
                ).casefold():
                    visible = False
                elif visible and suffixes and (
                    os.path.splitext(run.destination)[1].lstrip(".").casefold()
                    not in suffixes
                ):
                    visible = False
                elif visible and size_mode != "any":
                    size = int(run.total_bytes)
                    if size_mode == "gt" and size <= size_min:
                        visible = False
                    elif size_mode == "lt" and size >= size_min:
                        visible = False
                    elif size_mode == "between" and not (
                        size_min <= size <= size_max
                    ):
                        visible = False
                if visible and mtime_from:
                    visible = self._iso_epoch(run.finished_at) >= mtime_from
                if visible and mtime_to:
                    visible = self._iso_epoch(run.finished_at) <= mtime_to
            table.setRowHidden(row, not visible)
            if visible and select_id is not None and run is not None and run.id == select_id:
                target_row = row
        table.blockSignals(False)
        if target_row is not None:
            table.selectRow(target_row)

    @staticmethod
    def _iso_epoch(value: str) -> float:
        try:
            moment = datetime.fromisoformat(value)
        except (TypeError, ValueError):
            return 0.0
        if moment.tzinfo is None:
            moment = moment.astimezone()
        return moment.timestamp()

    def _selected_copy_run(self) -> CopyRunRecord | None:
        if not hasattr(self, "copy_history_table"):
            return None
        row = self.copy_history_table.currentRow()
        if row < 0:
            return None
        item = self.copy_history_table.item(row, 0)
        if item is None:
            return None
        try:
            return self._copy_runs.get(int(item.data(Qt.ItemDataRole.UserRole)))
        except (TypeError, ValueError):
            return None

    def _update_copy_run_actions(self) -> None:
        if not hasattr(self, "copy_run_open_button"):
            return
        has_run = self._selected_copy_run() is not None
        self.copy_run_open_button.setEnabled(has_run)
        self.copy_run_delete_button.setEnabled(has_run)
        self.copy_runs_clear_button.setEnabled(bool(self._copy_runs))

    def _open_selected_copy_run(self, _index=None) -> None:
        run = self._selected_copy_run()
        if run is None:
            return
        # 打开记录时目标目录若已被移动/删除，只在状态栏说明，不弹窗。
        self._open_path(run.destination, "无法打开复制目标", silent=True)

    def _delete_selected_copy_run(self) -> None:
        run = self._selected_copy_run()
        if run is None:
            return
        if not self._confirm(
            "删除复制记录",
            f"确定删除这条复制记录吗？\n\n任务：{run.task_name}\n"
            "只会删除记录，不会删除已经复制的文件。",
            "删除记录",
        ):
            return
        try:
            self.database.delete_copy_run(run.id)
        except Exception as exc:
            self._show_error("删除复制记录失败", str(exc))
            return
        self._refresh_copy_runs()
        self.status_label.setText("复制记录已删除。")

    def _clear_copy_runs(self) -> None:
        if not self._copy_runs:
            return
        if not self._confirm(
            "清空复制记录",
            f"确定清空全部 {len(self._copy_runs):,} 条复制记录吗？\n\n"
            "已经复制的文件不会被删除。",
            "清空记录",
        ):
            return
        try:
            removed = self.database.clear_copy_runs()
        except Exception as exc:
            self._show_error("清空复制记录失败", str(exc))
            return
        self._refresh_copy_runs()
        self.status_label.setText(f"已清空 {removed:,} 条复制记录。")

    def _build_results_tab(self) -> QWidget:
        page = PlainPage()
        # 与复制结果页一致：水平 Expanding，避免内容区被压成最窄尺寸。
        page.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self.results_page = page
        layout = page.layout

        # 每个搜索任务一个标签页：手动搜索和定时任务可以同时运行、各看各的结果；
        # 关闭标签页即停止该任务。顶部不再重复写“搜索结果”四个字（标签页上
        # 已经有任务名），只保留筛选按钮 + 统计行。
        # 没有任务时不放任何“占位标签页”：空状态只用下面那段提示文字表示，
        # 否则标签栏上会多出一个空白的、可点击的标签。
        self.results_tabs = RunTabs(
            close_tip="关闭这个标签页会停止对应的搜索任务",
            on_close=self._on_result_tab_closed,
        )
        self.results_tabs.close_requested = self._on_result_tab_close_requested
        self.results_tabs.setObjectName("RunTabs")
        # 没有任务时占位页不需要撑满：让标签页整体能缩到内容高度，
        # 下面的操作按钮才不会被挤出视野。
        self.results_tabs.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum
        )
        # 没有任务时标签栏隐藏；不再放透明占位层（它会挡住控件调试的点击）。
        self.results_tabs.tabBar().setVisible(False)

        # 筛选：所有筛选条件收进按钮弹层，结果列表占满剩余高度。
        self.result_filter_bar = ResultFilterBar(show_hierarchy=True)
        self.result_filter_edit = self.result_filter_bar.text_edit
        self.folder_filter_edit = self.result_filter_bar.folder_edit
        self.status_filter_combo = self.result_filter_bar.status_combo
        self.hierarchy_checkbox = self.result_filter_bar.hierarchy_checkbox
        self.hierarchy_checkbox.toggled.connect(self._on_hierarchy_toggled)
        self.result_filter_bar.changed.connect(self._schedule_result_filter)
        self.result_filter_button = FilterMenuButton(
            "筛选", summary="名称、文件夹、状态、类型、后缀、大小、修改时间与文件夹层级"
        )
        self.result_filter_button.set_body(self.result_filter_bar)
        self.result_filter_bar.clear_button.clicked.connect(
            self.result_filter_button.close_popup
        )
        page.result_filter_bar = self.result_filter_bar
        page.result_filter_button = self.result_filter_button

        # 当前标签页的统计与对比信息（切换标签页时按该任务的数据刷新）。
        # 筛选按钮并入统计行右端，不再单独占一整行：既去掉结果页上方的空白，
        # 又保持按钮靠右（筛选面板向左展开不会越过窗口左边缘）。
        stats_row = self._build_stats_row()
        stats_row.addWidget(self.result_filter_button)
        layout.addLayout(stats_row)

        # 对比说明属于描述性文字，已移除：保留对象仅为兼容既有引用，
        # 隐藏且不加入布局，避免在统计行与结果区之间留下空白。
        self.comparison_label = WrapLabel("")
        self.comparison_label.setObjectName("ComparisonLabel")
        cp = self.comparison_label.sizePolicy()
        cp.setVerticalPolicy(QSizePolicy.Policy.Fixed)
        self.comparison_label.setSizePolicy(cp)
        self.comparison_label.setVisible(False)

        # 标签页区按内容高度占位（列表本身至少 400px），页面负责整体滚动。
        layout.addWidget(self.results_tabs)
        self.results_model = ResultsTableModel(self)
        self.results_table = ResultsView()
        self.results_table.setModel(self.results_model)
        configure_result_table(self.results_table)
        self.results_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.results_table.customContextMenuRequested.connect(self._show_result_context_menu)
        self.results_table.doubleClicked.connect(self._on_result_double_clicked)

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
        # 剩余垂直空间吸收到底部：内容（统计、对比、标签区、按钮）保持
        # 顶部紧凑排列，窗口变高时不在上方留下大片空白。
        layout.addStretch(1)

        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(160)
        self._filter_timer.timeout.connect(self._apply_result_filters)
        self.results_tabs.currentChanged.connect(self._on_result_tab_changed)
        self.results_tabs.stop_button.clicked.connect(self._stop_current_result_run)
        self.results_tabs.clear_button.clicked.connect(
            self._clear_finished_result_runs
        )
        self._update_result_tab_tools()
        # 没有任务时把标签区高度收成 0（占位层已去掉），避免结果页上方留白。
        self.results_tabs.update_empty_overlay()
        return page

    def _build_stats_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)
        self.stat_values: dict[str, QLabel] = {}
        for key, label_text, color, background, border in STAT_CARDS:
            pill = QFrame()
            pill.setObjectName("StatPill")
            # 统计卡片保持自身高度，不随页面一起被垂直拉伸，避免结果页
            # 空状态下卡片被撑得很高、下方出现大片空白。
            pill.setSizePolicy(
                QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
            )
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
        # 来源筛选（手动 / 定时）与关键字收进“筛选”按钮，页面上只占一个按钮。
        self.history_filter_bar = ResultFilterBar(
            show_folder=False,
            show_kind=False,
            compact=True,
            show_search=True,
        )
        self.history_source_combo = self.history_filter_bar.search_combo
        self.history_source_combo.currentIndexChanged.connect(
            self._on_history_source_changed
        )
        self.history_filter_bar.text_edit.setPlaceholderText("筛选分组或关键字")
        self.history_filter_bar.changed.connect(self._on_history_filter_changed)
        self.history_filter_button = FilterMenuButton(
            "筛选", summary="来源、关键字、状态、后缀、大小与时间"
        )
        self.history_filter_button.set_body(self.history_filter_bar)
        self.history_filter_bar.clear_button.clicked.connect(
            self.history_filter_button.close_popup
        )
        header.addWidget(self.history_filter_button)
        self.load_more_history_button = QPushButton("加载更多")
        self.load_more_history_button.setObjectName("GhostButton")
        self.load_more_history_button.setVisible(False)
        self.load_more_history_button.clicked.connect(self._load_more_history)
        header.addWidget(self.load_more_history_button)
        layout.addLayout(header)

        self.history_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.history_splitter.setHandleWidth(10)
        self.history_splitter.setChildrenCollapsible(False)
        self.history_splitter.setObjectName("HistorySplitter")

        # 与收藏夹相同的左栏：外层 Panel + 分组树（分组可逐级展开）。
        self.history_panel = CategoryPanel("搜索分组")
        self.history_panel.collapsedChanged.connect(
            self._on_history_category_toggled
        )
        groups_layout = self.history_panel.body
        self.history_tree = RecordTree()
        self.history_tree.itemSelectionChanged.connect(
            self._on_history_group_selected
        )
        self.history_tree.itemDoubleClicked.connect(
            self._on_history_tree_double_clicked
        )
        self.history_tree.itemExpanded.connect(self._on_history_item_expanded)
        self.history_tree.itemCollapsed.connect(self._on_history_item_collapsed)
        # 分组树：至少 400px 高，只上下滑动；长名称换行不截断。
        configure_list_widget(self.history_tree)
        enable_kinetic_scrolling(self.history_tree)
        groups_layout.addWidget(self.history_tree, 1)

        # 右侧：选中分组后显示该组的运行记录；未选中时显示占位。
        runs_panel = QFrame()
        runs_panel.setObjectName("Panel")
        runs_layout = QVBoxLayout(runs_panel)
        runs_layout.setContentsMargins(12, 12, 12, 10)
        runs_layout.setSpacing(8)
        runs_header = QHBoxLayout()
        runs_header.setSpacing(8)
        self.history_runs_title = QLabel("运行记录")
        self.history_runs_title.setObjectName("PanelTitle")
        self.history_runs_title.setWordWrap(True)
        runs_header.addWidget(self.history_runs_title, 1)
        runs_layout.addLayout(runs_header)
        self.history_runs_stack = QStackedWidget()
        self.history_runs_placeholder = QLabel(
            "单击左侧分组可查看该组的每次运行；双击某行或双击分组可加载当时的搜索结果。"
        )
        self.history_runs_placeholder.setObjectName("HintLabel")
        self.history_runs_placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.history_runs_placeholder.setWordWrap(True)
        self.history_runs_table = QTableWidget(0, 5)
        self.history_runs_table.setHorizontalHeaderLabels(
            ("开始时间", "结果", "变化", "匹配方式", "状态")
        )
        self.history_runs_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.history_runs_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.history_runs_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.history_runs_table.setAlternatingRowColors(True)
        self.history_runs_table.setShowGrid(False)
        self.history_runs_table.verticalHeader().setVisible(False)
        self.history_runs_table.verticalHeader().setDefaultSectionSize(34)
        self.history_runs_table.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        history_header = self.history_runs_table.horizontalHeader()
        history_header.setMinimumSectionSize(56)
        # 状态列写的是“手动 · 已保存”这类短句，列太窄会换行成两截被截断。
        self.history_runs_table.setWordWrap(False)
        history_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        history_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        history_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        history_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        history_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.history_runs_table.setColumnWidth(0, 150)
        self.history_runs_table.setColumnWidth(1, 74)
        self.history_runs_table.setColumnWidth(3, 90)
        self.history_runs_table.setColumnWidth(4, 112)
        # 每个列表至少 400px 高，只上下滑动。
        configure_table_list(self.history_runs_table)
        self.history_runs_table.itemSelectionChanged.connect(
            self._update_history_actions
        )
        self.history_runs_table.doubleClicked.connect(
            self._on_history_run_double_clicked
        )
        enable_kinetic_scrolling(self.history_runs_table)
        self.history_runs_stack.addWidget(self.history_runs_table)
        self.history_runs_stack.addWidget(self.history_runs_placeholder)
        runs_layout.addWidget(self.history_runs_stack, 1)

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
        runs_layout.addLayout(buttons)

        self.history_splitter.addWidget(self.history_panel)
        self.history_splitter.addWidget(runs_panel)
        self.history_splitter.setStretchFactor(0, 0)
        self.history_splitter.setStretchFactor(1, 1)
        self.history_splitter.setSizes([300, 900])
        layout.addWidget(self.history_splitter, 1)

        self.history_empty_label = QLabel(
            "还没有搜索记录。\n完成第一次搜索后，记录会出现在这里。"
        )
        self.history_empty_label.setObjectName("HintLabel")
        self.history_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.history_empty_label.setWordWrap(True)
        self.history_empty_label.setVisible(False)
        layout.addWidget(self.history_empty_label)
        return page

    @property
    def history_list(self) -> QTreeWidget:
        """兼容旧调用方/测试：搜索记录左栏（分组树）。"""

        return self.history_tree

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
        self.favorites_splitter.setObjectName("FavoritesSplitter")

        # 左侧分类栏：有“收起 / 展开分类”按钮，列表本身没有全部展开按钮。
        self.favorites_panel = CategoryPanel("收藏夹分类")
        self.favorites_panel.collapsedChanged.connect(
            self._on_favorites_category_toggled
        )
        folders_layout = self.favorites_panel.body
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
        configure_list_widget(self.favorites_folder_list)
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
        files_header = QHBoxLayout()
        files_header.setSpacing(8)
        self.favorite_files_title = QLabel("收藏的文件")
        self.favorite_files_title.setObjectName("PanelTitle")
        files_header.addWidget(self.favorite_files_title, 1)
        files_layout.addLayout(files_header)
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
        self.favorite_files_table.verticalHeader().setVisible(False)
        self.favorite_files_table.verticalHeader().setDefaultSectionSize(34)
        self.favorite_files_table.setVerticalScrollMode(
            QTableWidget.ScrollMode.ScrollPerPixel
        )
        enable_kinetic_scrolling(self.favorite_files_table)
        fav_header = self.favorite_files_table.horizontalHeader()
        fav_header.setMinimumSectionSize(56)
        fav_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        fav_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        fav_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        fav_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        fav_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        self.favorite_files_table.setColumnWidth(1, 110)
        self.favorite_files_table.setColumnWidth(2, 82)
        self.favorite_files_table.setColumnWidth(3, 140)
        self.favorite_files_table.setColumnWidth(4, 280)
        # 文件名（第 0 列）完整显示；列表至少 400px，只上下滑动。
        configure_table_list(self.favorite_files_table, name_columns=(0,))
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

        self.favorites_splitter.addWidget(self.favorites_panel)
        self.favorites_splitter.addWidget(files_panel)
        self.favorites_splitter.setStretchFactor(0, 0)
        self.favorites_splitter.setStretchFactor(1, 1)
        self.favorites_splitter.setSizes([240, 1000])
        layout.addWidget(self.favorites_splitter, 1)
        return page

    def _on_records_segment_changed(self, index: int) -> None:
        """记录页：搜索记录 / 复制记录 / 定时任务记录 共用一页。"""

        labels = ("search", "copy", "schedule_runs")
        self._record_category = labels[max(0, min(len(labels) - 1, index))]
        self._show_tab("records")
        self.records_stack.setCurrentIndex(index)
        self._refresh_record_category()
        self.settings.setValue("window/records_segment", self._record_category)

    def _refresh_record_category(self) -> None:
        category = self._record_category
        if category == "search":
            self._refresh_history()
        elif category == "copy":
            self._refresh_copy_runs()
        else:
            self._refresh_scheduled_task_runs()
        self._update_records_badge()

    def _update_records_badge(self) -> None:
        if not hasattr(self, "records_badge"):
            return
        history_total = getattr(self, "_history_total", 0)
        copy_total = len(getattr(self, "_copy_runs", {}))
        run_total = len(getattr(self, "_scheduled_runs", {}))
        self.records_badge.setText(
            f"搜索 {history_total:,} · 复制 {copy_total:,} · 任务 {run_total:,}"
        )

    def _on_search_segment_changed(self, index: int) -> None:
        """搜索页：搜索参数（0）/ 搜索结果（1）。"""

        self._search_category = "params" if index == 0 else "results"
        self._show_tab("search")
        self.search_stack.setCurrentIndex(0 if index == 0 else 1)
        if self._search_category == "results":
            self._apply_result_filters()
        self.settings.setValue("window/search_segment", self._search_category)

    def _on_copy_segment_changed(self, index: int) -> None:
        labels = ("copy_params", "copy_results")
        self._copy_category = labels[max(0, min(len(labels) - 1, index))]
        self._show_tab("copy")
        self.copy_stack.setCurrentIndex(0 if index == 0 else 1)
        if self._copy_category == "copy_results":
            self._apply_copy_result_filter()
        self.settings.setValue("window/copy_segment", self._copy_category)

    def _on_schedule_segment_changed(self, index: int) -> None:
        self._schedule_category = "copy" if index == 1 else "search"
        self._show_tab("schedule")
        self.schedule_stack.setCurrentIndex(1 if index == 1 else 0)
        self._refresh_scheduled_tasks()
        self._refresh_copy_tasks()
        self.settings.setValue("window/schedule_segment", self._schedule_category)

    def _on_schedule_filter_changed(self, _index: int) -> None:
        self._schedule_filter = str(
            self.schedule_filter_combo.currentData() or "all"
        )
        self._refresh_scheduled_tasks()
        self._refresh_copy_tasks()

    def _schedule_task_visible(self, enabled: bool) -> bool:
        if self._schedule_filter == "enabled":
            return bool(enabled)
        if self._schedule_filter == "disabled":
            return not enabled
        return True

    def _on_history_source_changed(self, _index: int) -> None:
        self._history_source_filter = str(
            self.history_source_combo.currentData() or "all"
        )
        self._refresh_history()

    def _on_history_filter_changed(self) -> None:
        bar = getattr(self, "history_filter_bar", None)
        self._history_keyword = (bar.text_edit.text() if bar else "").strip()
        if hasattr(self, "history_filter_button"):
            self.history_filter_button.set_active(bool(bar and bar.is_active()))
        self._refresh_history()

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
        window_size_action = QAction("窗口大小与位置", self)
        window_size_action.setShortcut(QKeySequence("Ctrl+W"))
        window_size_action.setToolTip("设置最小窗口大小和下一次显示的大小与位置（带预览）")
        window_size_action.triggered.connect(self.open_window_size_dialog)
        file_menu.addAction(window_size_action)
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
        help_menu.addSeparator()
        self.debug_action = QAction("控件调试窗口…", self)
        self.debug_action.setCheckable(True)
        self.debug_action.setChecked(False)
        self.debug_action.setToolTip(
            "打开一个独立调试窗口：鼠标变十字，悬停高亮控件，"
            "点击把上方显示的全部信息复制到剪贴板；关闭调试窗口即退出"
        )
        self.debug_action.setShortcut(QKeySequence("Ctrl+D"))
        self.debug_action.toggled.connect(self._on_debug_toggled)
        help_menu.addAction(self.debug_action)

    def _on_debug_toggled(self, enabled: bool) -> None:
        """切换控件调试模式：打开/关闭独立调试窗口。"""

        inspector = getattr(self, "_inspector", None)
        if inspector is None:
            return
        if enabled:
            inspector.activate()
            self.status_label.setText(
                "控件调试已开启：点击控件复制全部信息；关闭调试窗口即退出"
            )
        else:
            inspector.deactivate()

    def _install_shortcuts(self) -> None:
        bindings = (
            ("Ctrl+F", self._focus_query),
            ("Ctrl+L", self._focus_root),
            ("F5", self.start_search),
            ("Esc", self._handle_escape),
        )
        # Ctrl+1~9 只按“当前显示位置”选择标签，标签被拖动后仍然正确。
        for position in range(1, 10):
            bindings = bindings + (
                (
                    f"Ctrl+{position}",
                    (lambda pos=position: self._show_tab_at(pos)),
                ),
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

    def _stop_all_workers(self) -> bool:
        """退出前停止所有正在运行的搜索 / 复制任务；线程没停下返回 False。"""

        ok = True
        for run in self._active_runs():
            worker = run.worker
            if worker is None:
                continue
            worker.stop()
            if not worker.wait(15000):
                ok = False
        return ok

    def _quit_application(self) -> None:
        self._really_quit = True
        if not self._stop_all_workers():
            self._really_quit = False
            self._show_info(
                "正在停止任务",
                "仍有任务线程在保存结果，请稍候再退出。",
            )
            return
        self._sync_run_flags()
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
            # 旧版本从未写过该键时不能当作“用户勾选过”，否则恢复配置期间
            # 的 setChecked 会把默认值写回 QSettings，出现“没勾选却自动合并”。
            self.merge_history_checkbox.setChecked(
                self._setting_bool("history/merge_same", False)
                if self.settings.contains("history/merge_same")
                else False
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

        copy_source = self.settings.value("copy/source", "", type=str) or ""
        if copy_source:
            self.copy_source_edit.setText(copy_source)
        copy_destination = self.settings.value("copy/destination", "", type=str) or ""
        if copy_destination:
            self.copy_destination_edit.setText(copy_destination)
        self.copy_task_name_edit.setText(
            self.settings.value("copy/name", "", type=str) or ""
        )
        copy_mode = self.settings.value("copy/mode", "mirror", type=str) or "mirror"
        mode_index = self.copy_mode_combo.findData(copy_mode)
        if mode_index >= 0:
            self.copy_mode_combo.setCurrentIndex(mode_index)
        self.copy_name_filters_edit.setText(
            self.settings.value("copy/name_filters", "", type=str) or ""
        )
        self.copy_suffix_filters_edit.setText(
            self.settings.value("copy/suffix_filters", "", type=str) or ""
        )
        self.copy_skip_hidden_checkbox.setChecked(
            self._setting_bool("copy/skip_hidden", False)
        )

        if self.favorites is not None:
            self.favorites_root_edit.setText(str(self.favorites.root))
        else:
            self.favorites_root_edit.setText(
                self.settings.value("favorites/root", "", type=str) or ""
            )
            self.favorites_root_edit.setEnabled(False)
            self.favorites_apply_button.setEnabled(False)
            self.favorites_browse_button.setEnabled(False)

        self._restore_window_geometry()

        splitter_sizes = self.settings.value("window/favorites_splitter_sizes")
        if isinstance(splitter_sizes, list) and len(splitter_sizes) == 2:
            try:
                restored = [int(value) for value in splitter_sizes]
                if restored[0] > 100 and restored[1] > 100:
                    self.favorites_splitter.setSizes(restored)
            except (TypeError, ValueError):
                pass
        history_sizes = self.settings.value("window/history_splitter_sizes")
        if isinstance(history_sizes, list) and len(history_sizes) == 2:
            try:
                restored = [int(value) for value in history_sizes]
                if restored[0] > 100 and restored[1] > 100:
                    self.history_splitter.setSizes(restored)
            except (TypeError, ValueError):
                pass

        # 分类栏收起状态（收起后只留一条窄条，宽度单独记在下面）。
        self._load_expanded_groups()
        if self._setting_bool("window/favorites_category_collapsed", False):
            self._set_splitter_collapsed(
                self.favorites_splitter,
                self.favorites_panel,
                True,
                default_first=240,
                collapsed_size=CategoryPanel.COLLAPSED_WIDTH,
                expanded_size=1000,
            )
        else:
            self.favorites_splitter.setHandleWidth(10)
        if self._setting_bool("window/history_category_collapsed", False):
            self._set_splitter_collapsed(
                self.history_splitter,
                self.history_panel,
                True,
                default_first=300,
                collapsed_size=CategoryPanel.COLLAPSED_WIDTH,
                expanded_size=900,
            )
        else:
            self.history_splitter.setHandleWidth(10)

        # 子页选择（记录 / 复制 / 定时任务）与来源筛选。
        self._restore_segments()
        self.history_source_combo.blockSignals(True)
        source_index = self.history_source_combo.findData(
            self.settings.value("history/source_filter", "all", type=str) or "all"
        )
        self.history_source_combo.setCurrentIndex(max(0, source_index))
        self.history_source_combo.blockSignals(False)
        self._history_source_filter = str(
            self.history_source_combo.currentData() or "all"
        )

        self._restore_tab_order()
        index = self._tab_index(
            self.settings.value("window/tab_key", "", type=str) or ""
        )
        if index < 0:
            # Migration from the pre-1.5 fixed tab order.
            try:
                legacy_index = int(self.settings.value("window/tab", -1))
            except (TypeError, ValueError):
                legacy_index = -1
            legacy_keys = (
                "settings",
                "results",
                "copy",
                "history",
                "favorites",
                "schedule",
                "schedule_runs",
            )
            if 0 <= legacy_index < len(legacy_keys):
                index = self._tab_index(legacy_keys[legacy_index])
        if 0 <= index < self.tabs.count():
            self.tabs.setCurrentIndex(index)
        self._clamp_to_screen()

    def _set_splitter_collapsed(
        self,
        splitter: QSplitter,
        panel: CategoryPanel,
        collapsed: bool,
        *,
        default_first: int,
        collapsed_size: int,
        expanded_size: int,
    ) -> None:
        """收起 / 展开左侧分类栏，并保持右侧内容占满剩余宽度。"""

        sizes = splitter.sizes()
        second = sizes[1] if len(sizes) > 1 else expanded_size
        if collapsed:
            self._splitter_expanded_sizes[splitter.objectName()] = (
                sizes[0] if sizes and sizes[0] > 0 else default_first,
                second,
            )
            panel.set_collapsed(True)
            if splitter.handleWidth() > 0:
                splitter.setHandleWidth(0)
            splitter.setSizes([collapsed_size, max(1, second)])
        else:
            panel.set_collapsed(False)
            if splitter.handleWidth() == 0:
                splitter.setHandleWidth(10)
            saved = self._splitter_expanded_sizes.get(splitter.objectName())
            first = saved[0] if saved else default_first
            width = max(panel.minimumWidth(), int(first))
            splitter.setSizes([width, max(1, second)])

    def _on_history_category_toggled(self, collapsed: bool) -> None:
        self._set_splitter_collapsed(
            self.history_splitter,
            self.history_panel,
            collapsed,
            default_first=300,
            collapsed_size=CategoryPanel.COLLAPSED_WIDTH,
            expanded_size=900,
        )
        self.settings.setValue("window/history_category_collapsed", collapsed)

    def _on_favorites_category_toggled(self, collapsed: bool) -> None:
        self._set_splitter_collapsed(
            self.favorites_splitter,
            self.favorites_panel,
            collapsed,
            default_first=240,
            collapsed_size=CategoryPanel.COLLAPSED_WIDTH,
            expanded_size=1000,
        )
        self.settings.setValue("window/favorites_category_collapsed", collapsed)

    # ----------------------------------------------------- group expansion ---
    def _on_history_item_expanded(self, item: QTreeWidgetItem) -> None:
        key = str(item.data(0, Qt.ItemDataRole.UserRole) or "")
        if key:
            self._expanded_groups.add(key)
            self._save_expanded_groups()

    def _on_history_item_collapsed(self, item: QTreeWidgetItem) -> None:
        key = str(item.data(0, Qt.ItemDataRole.UserRole) or "")
        if key and key in self._expanded_groups:
            self._expanded_groups.discard(key)
            self._save_expanded_groups()

    def _save_expanded_groups(self) -> None:
        if not hasattr(self, "settings"):
            return
        self.settings.setValue(
            "window/expanded_groups", sorted(self._expanded_groups)
        )

    def _load_expanded_groups(self) -> None:
        stored = self.settings.value("window/expanded_groups", [], type=list)
        groups: set[str] = set()
        if isinstance(stored, (list, tuple)):
            for value in stored:
                text = str(value or "")
                if text:
                    groups.add(text)
        self._expanded_groups = groups

    def _restore_segments(self) -> None:
        records = {
            "search": 0,
            "copy": 1,
            "schedule_runs": 2,
            "history": 0,
            "copy_runs": 1,
        }.get(
            str(self.settings.value("window/records_segment", "search", type=str) or "search"),
            0,
        )
        self.records_segments.set_current_index(records, notify=False)
        self.records_stack.setCurrentIndex(records)
        self._record_category = ("search", "copy", "schedule_runs")[records]

        copy = {
            "copy_params": 0,
            "params": 0,
            "copy_results": 1,
            "copy_runs": 1,
        }.get(
            str(self.settings.value("window/copy_segment", "copy_params", type=str) or "copy_params"),
            0,
        )
        self.copy_segments.set_current_index(copy, notify=False)
        self.copy_stack.setCurrentIndex(copy)
        self._copy_category = ("copy_params", "copy_results")[copy]

        search = 1 if str(
            self.settings.value("window/search_segment", "params", type=str) or "params"
        ) in ("results", "search_results") else 0
        self.search_segments.set_current_index(search, notify=False)
        self.search_stack.setCurrentIndex(search)
        self._search_category = "results" if search == 1 else "params"

        schedule = 1 if str(
            self.settings.value("window/schedule_segment", "search", type=str) or "search"
        ) == "copy" else 0
        self.schedule_segments.set_current_index(schedule, notify=False)
        self.schedule_stack.setCurrentIndex(schedule)
        self._schedule_category = "copy" if schedule == 1 else "search"

        quiet_collapsed = self.settings.value("window/quiet_collapsed", None)
        if quiet_collapsed is None:
            self._apply_quiet_collapsed(True)
        else:
            self._apply_quiet_collapsed(self._setting_bool("window/quiet_collapsed", True))

    # ------------------------------------------------------- window geometry ---
    def normal_window_rect(self) -> tuple[int, int, int, int]:
        """窗口的“普通”位置与大小（最大化时取还原后的矩形）。

        最大化状态下 ``saveGeometry()`` 存的是最大化矩形，无法记录用户原来
        的窗口大小，所以位置和大小单独按这个矩形保存。普通状态下直接用
        几何矩形，不去读 ``normalGeometry()``（它带系统边框偏移，两者并不
        相等，会导致每次保存/恢复都产生几个像素的偏移）。
        """

        if self.isMaximized() or self.isFullScreen():
            normal = self.normalGeometry()
            if normal.isValid() and normal.width() > 0 and normal.height() > 0:
                return (normal.x(), normal.y(), normal.width(), normal.height())
        geometry = self.geometry()
        return (geometry.x(), geometry.y(), geometry.width(), geometry.height())

    def _saved_window_rect(self) -> tuple[int, int, int, int] | None:
        explicit = self._saved_next_rect()
        if explicit is not None:
            # 在“窗口大小与位置”里手动设置过：下次启动以它为准。
            return explicit
        x = self.settings.value("window/x", None)
        y = self.settings.value("window/y", None)
        width = self.settings.value("window/width", None)
        height = self.settings.value("window/height", None)
        if None in (x, y, width, height):
            return None
        try:
            rect = (int(x), int(y), int(width), int(height))
        except (TypeError, ValueError):
            return None
        if rect[2] < 200 or rect[3] < 150:
            return None
        return rect

    def _saved_next_rect(self) -> tuple[int, int, int, int] | None:
        """在“窗口大小与位置”里手动设置的下一次显示矩形。

        设置过之后优先使用它；在界面上拖动 / 缩放窗口时会被清掉，改回
        自动记录窗口的实际位置和大小。
        """

        x = self.settings.value("window/next/x", None)
        y = self.settings.value("window/next/y", None)
        width = self.settings.value("window/next/width", None)
        height = self.settings.value("window/next/height", None)
        if None in (x, y, width, height):
            return None
        try:
            rect = (int(x), int(y), int(width), int(height))
        except (TypeError, ValueError):
            return None
        if rect[2] < 200 or rect[3] < 150:
            return None
        return rect

    def _clear_next_window_rect(self) -> None:
        for key in ("x", "y", "width", "height"):
            self.settings.remove(f"window/next/{key}")
        self.settings.remove("window/next/maximized")

    def saved_minimum_size(self) -> tuple[int, int]:
        try:
            width = int(self.settings.value("window/min_width", 760))
            height = int(self.settings.value("window/min_height", 440))
        except (TypeError, ValueError):
            return (760, 440)
        if width < 320 or height < 240:
            return (760, 440)
        return (width, height)

    def _apply_minimum_size(self) -> None:
        width, height = self.saved_minimum_size()
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            # 离屏 / 极小屏幕下也别让最小尺寸超过屏幕，否则窗口无法正常显示。
            width = min(width, max(320, available.width()))
            height = min(height, max(240, available.height()))
        self.setMinimumSize(width, height)

    def planned_window_rect(self) -> tuple[int, int, int, int]:
        """下次启动时窗口会用的矩形（手动设置优先，否则用当前窗口的）。"""

        planned = self._saved_next_rect()
        if planned is not None:
            return planned
        return self.normal_window_rect()

    def apply_window_layout(
        self,
        *,
        minimum_size: tuple[int, int] | None = None,
        rect: tuple[int, int, int, int] | None = None,
        maximized: bool | None = None,
        use_current: bool = False,
        persist: bool = True,
        resize_now: bool = False,
    ) -> None:
        """保存“下一次显示”的窗口布局，可选地立即应用。

        - ``minimum_size``：窗口最小尺寸。
        - ``rect``：下一次启动时的窗口位置与大小；``use_current`` 表示改回
          自动记录当前窗口。
        - ``maximized``：下次启动是否最大化。
        """

        if minimum_size is not None:
            width = max(320, int(minimum_size[0]))
            height = max(240, int(minimum_size[1]))
            if persist:
                self.settings.setValue("window/min_width", width)
                self.settings.setValue("window/min_height", height)
            self._apply_minimum_size()
        if persist:
            if use_current:
                self._clear_next_window_rect()
            elif rect is not None:
                x, y, width, height = (int(value) for value in rect)
                self.settings.setValue("window/next/x", x)
                self.settings.setValue("window/next/y", y)
                self.settings.setValue("window/next/width", width)
                self.settings.setValue("window/next/height", height)
            if maximized is not None:
                self.settings.setValue("window/next/maximized", bool(maximized))
            self.settings.sync()
        if resize_now:
            target = self.planned_window_rect()
            x, y, width, height = self.window_rect_on_screen(target)
            if self.isMaximized() or self.isFullScreen():
                self.showNormal()
            if width != self.width() or height != self.height():
                self.resize(max(self.minimumWidth(), 1), max(self.minimumHeight(), 1))
                self.resize(width, height)
            if x != self.x() or y != self.y():
                self.move(x, y)
            if maximized is not None:
                if maximized:
                    self.showMaximized()
                else:
                    self.showNormal()
            # 立即应用不等于“手动设置下次显示”：之后照常自动记录当前窗口。
            self._clear_next_window_rect()
            self._schedule_geometry_save()

    def open_window_size_dialog(self) -> "WindowSizeDialog":
        """打开“窗口大小与位置”对话框（带预览）。"""

        dialog = WindowSizeDialog(
            self,
            minimum=self.saved_minimum_size(),
            rect=self.planned_window_rect(),
            maximized=self._setting_bool("window/next/maximized", self.isMaximized()),
        )
        self.window_size_dialog = dialog
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return dialog
        self.apply_window_layout(
            minimum_size=dialog.minimum_size(),
            rect=dialog.window_rect(),
            maximized=dialog.maximized(),
            persist=True,
            resize_now=False,
        )
        self.settings.sync()
        self.status_label.setText(
            "窗口大小已保存：下次启动时窗口为 "
            f"{dialog.window_rect()[2]} × {dialog.window_rect()[3]}，"
            f"位置 ({dialog.window_rect()[0]}, {dialog.window_rect()[1]})"
            + ("，并最大化显示。" if dialog.maximized() else "。")
        )
        return dialog

    def window_rect_on_screen(
        self, rect: tuple[int, int, int, int]
    ) -> tuple[int, int, int, int]:
        """把保存的矩形放进当前可见的屏幕范围。

        显示器分辨率变小、窗口被移到已拔掉的副屏时，标题栏不会跑出屏幕。
        """

        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return rect
        available = screen.availableGeometry()
        area = available
        for candidate in QApplication.screens():
            area_candidate = candidate.availableGeometry()
            if area_candidate.intersects(available):
                area = available.united(area_candidate)
        max_width = max(760, area.width() - 24)
        max_height = max(440, area.height() - 24)
        x, y, width, height = rect
        width = max(760, min(width, max_width))
        height = max(440, min(height, max_height))
        # 先按窗口中心点判断它在哪块屏幕上：中心点不在任何屏幕内时再拉回来。
        center = QRect(x, y, width, height).center()
        if area.contains(center):
            return (x, y, width, height)
        x = area.left() + max(0, (area.width() - width) // 2)
        y = area.top() + max(0, (area.height() - height) // 2)
        return (x, y, width, height)

    def _restore_window_geometry(self) -> None:
        # 最小尺寸先生效：恢复的矩形小于它时会被自动放大。
        self._apply_minimum_size()
        geometry = self.settings.value("window/geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        saved = self._saved_window_rect()
        if saved is not None:
            self._pending_window_rect = self.window_rect_on_screen(saved)
            x, y, width, height = self._pending_window_rect
            # 先摆大小再摆位置：最大化的窗口只更新还原后使用的矩形。
            self.resize(width, height)
            self.move(x, y)
        maximized = self.settings.value("window/next/maximized", None)
        if maximized is None:
            maximized = self._setting_bool("window/maximized", False)
        else:
            maximized = self._setting_bool("window/next/maximized", False)
        if maximized:
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

    def _apply_pending_window_rect(self) -> None:
        """窗口首次显示时再摆一次位置和大小。

        窗口处于隐藏状态时，``restoreGeometry`` / ``resize`` 会被旧尺寸或
        样式相关的尺寸调整截断（尺寸在第一次显示时才最终确定），导致恢复
        后的大小不对。所以保存的矩形先记下来，显示时再应用一次。
        """

        rect = getattr(self, "_pending_window_rect", None)
        if rect is None:
            return
        self._pending_window_rect = None
        if self._restoring_settings:
            return
        x, y, width, height = self.window_rect_on_screen(rect)
        # 首次显示时窗口可能被窗口系统截断过（例如按屏幕大小压窄），直接
        # resize 不一定会变宽：先缩到最小尺寸再放大，避免沿用被截断的宽度。
        if width != self.width() or height != self.height():
            self.resize(
                max(self.minimumWidth(), 1), max(self.minimumHeight(), 1)
            )
            self.resize(width, height)
        if x != self.x() or y != self.y():
            self.move(x, y)
        # 刚恢复的这段不算用户改动；否则程序化设置窗口时排队的
        # resize/move 事件会带回显示过程中的临时尺寸和位置并覆盖保存值。
        self._window_rect_saved = True

    def _save_window_geometry(self) -> None:
        if self._restoring_settings:
            return
        self.settings.setValue("window/geometry", self.saveGeometry())
        x, y, width, height = self.normal_window_rect()
        self.settings.setValue("window/x", int(x))
        self.settings.setValue("window/y", int(y))
        self.settings.setValue("window/width", int(width))
        self.settings.setValue("window/height", int(height))
        self.settings.setValue("window/maximized", self.isMaximized())
        # 最小尺寸只在用户设置过时保留；默认值不落盘，避免和旧配置混淆。
        if self.settings.value("window/min_width", None) is not None:
            self.settings.setValue("window/min_width", int(self.minimumWidth()))
            self.settings.setValue("window/min_height", int(self.minimumHeight()))

    def _clamp_to_screen(self) -> None:
        """Keep a restored geometry inside the current monitor."""

        if self._restoring_settings:
            return
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        if not self.isMaximized() and not self.isFullScreen():
            x, y, width, height = self.window_rect_on_screen(
                (self.x(), self.y(), self.width(), self.height())
            )
            if width != self.width() or height != self.height():
                self.resize(width, height)
            if x != self.x() or y != self.y():
                self.move(x, y)
            return
        # 最大化时保持系统给的矩形，只在完全跑到屏幕外时挪回来。
        width, height = self.width(), self.height()
        x = min(max(self.x(), available.left()), max(available.left(), available.right() - width + 1))
        y = min(max(self.y(), available.top()), max(available.top(), available.bottom() - height + 1))
        if x != self.x() or y != self.y():
            self.move(x, y)

    def _save_settings(self) -> None:
        if self._restoring_settings:
            return
        if self._syncing_toggles:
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
        self._save_window_geometry()
        # 收起时左栏宽度没有参考意义，只在展开状态记录左右宽度。
        if not self.favorites_panel.is_collapsed():
            self.settings.setValue(
                "window/favorites_splitter_sizes", self.favorites_splitter.sizes()
            )
        if not self.history_panel.is_collapsed():
            self.settings.setValue(
                "window/history_splitter_sizes", self.history_splitter.sizes()
            )
        self.settings.setValue(
            "window/favorites_category_collapsed",
            self.favorites_panel.is_collapsed(),
        )
        self.settings.setValue(
            "window/history_category_collapsed",
            self.history_panel.is_collapsed(),
        )
        self._save_expanded_groups()
        self.settings.setValue("window/history_group_key", self._last_history_group_key)
        self.settings.setValue(
            "window/tab_key",
            str(self.tabs.tabBar().tabData(self.tabs.currentIndex()) or ""),
        )
        self.settings.setValue("window/records_segment", self._record_category)
        self.settings.setValue("window/search_segment", self._search_category)
        self.settings.setValue("window/copy_segment", self._copy_category)
        self.settings.setValue("window/schedule_segment", self._schedule_category)
        self.settings.setValue("window/quiet_collapsed", not self.quiet_toggle.isChecked())
        self.settings.setValue("history/source_filter", self._history_source_filter)
        self._save_tab_order()
        self.settings.setValue("copy/source", self.copy_source_edit.text().strip())
        self.settings.setValue(
            "copy/destination", self.copy_destination_edit.text().strip()
        )
        self.settings.setValue("copy/name", self.copy_task_name_edit.text().strip())
        self.settings.setValue(
            "copy/mode", self.copy_mode_combo.currentData() or "mirror"
        )
        self.settings.setValue(
            "copy/name_filters", self.copy_name_filters_edit.text().strip()
        )
        self.settings.setValue(
            "copy/suffix_filters", self.copy_suffix_filters_edit.text().strip()
        )
        self.settings.setValue(
            "copy/skip_hidden", self.copy_skip_hidden_checkbox.isChecked()
        )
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

    def _on_history_merge_toggled(self, checked: bool) -> None:
        """合并开关只在用户真实操作时落库，恢复配置期间不得回写。"""

        if self._syncing_toggles or self._restoring_settings:
            return
        self._save_settings()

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

    # ------------------------------------------------------------ task runs ---
    # 同时运行的搜索 / 复制任务：每个任务一个标签页，定时任务也走同一套流程，
    # 只是带上“定时任务”标识；关闭标签页 = 停止该任务。
    def _new_run_key(self, kind: str, automated: bool) -> str:
        self._run_counter += 1
        prefix = "sched" if automated else "run"
        return f"{kind}-{prefix}-{self._run_counter}"

    def _run_page(self, run: TaskRun) -> QWidget:
        """新建任务标签页（搜索表格或复制日志表），并把它挂到对应结果页。"""

        if run.is_search:
            page = self._create_search_run_page(run)
            self.results_tabs.add_run(run.key, run.title, page, tooltip=run.detail)
            self._set_results_placeholder_visible(False)
        else:
            page = self._create_copy_run_page(run)
            self.copy_results_tabs.add_run(run.key, run.title, page, tooltip=run.detail)
            self._set_copy_placeholder_visible(False)
        run.page = page
        return page

    def _register_run(self, run: TaskRun) -> TaskRun:
        self._runs[run.key] = run
        self._sync_run_flags()
        self._update_run_badges()
        return run

    def _sync_run_flags(self) -> None:
        """保持旧字段与多任务状态一致（测试、菜单和按钮依赖它们）。"""

        self._is_searching = any(
            item.is_search and item.active for item in self._runs.values()
        )
        search_run = self._current_search_run()
        self.worker = (
            search_run.worker
            if search_run is not None and search_run.active
            else None
        )
        task_run = self._running_task_run("search")
        self._task_worker = (
            task_run.worker if task_run is not None and task_run.active else None
        )
        self._task_running_id = (
            task_run.task_id if task_run is not None and task_run.active else None
        )
        copy_run = self._running_task_run("copy")
        self._copy_worker = (
            copy_run.worker if copy_run is not None and copy_run.active else None
        )
        self._copy_running_task_id = (
            copy_run.task_id if copy_run is not None and copy_run.active else None
        )
        self._copy_automated = bool(
            copy_run is not None and copy_run.active and copy_run.automated
        )
        self._copy_running_task = (
            (self._copy_tasks.get(copy_run.task_id) if copy_run else None)
            if copy_run is not None and copy_run.active
            else None
        )

    def _run_for_worker(self, worker) -> TaskRun | None:
        if worker is None:
            return None
        for run in self._runs.values():
            if run.worker is worker:
                return run
        return None

    def _running_for(self, worker) -> TaskRun | None:
        """返回仍然有效（标签页没被关闭）的任务记录，已关闭的返回 None。"""

        run = self._run_for_worker(worker)
        if run is None or not run.active:
            return None
        return run

    def _runs_of(self, kind: str) -> list[TaskRun]:
        return [run for run in self._runs.values() if run.kind == kind]

    def _running_task_run(self, kind: str) -> TaskRun | None:
        for run in self._runs.values():
            if run.kind == kind and run.active and run.automated:
                return run
        return None

    def _active_runs(self) -> list[TaskRun]:
        return [run for run in self._runs.values() if run.active]

    def _execute_search_run(self, run: TaskRun) -> None:
        """开始执行一个搜索任务（手动或定时），并把它接到自己的标签页上。"""

        worker = SearchWorker(
            run.payload["options"],
            self.database_path,
            self,
            merge_history=bool(run.payload.get("merge_history")),
            baseline_search_id=run.payload.get("baseline_id"),
            schedule_task=run.payload.get("task"),
        )
        run.worker = worker
        worker.baseline_ready.connect(self._on_baseline_ready)
        worker.batch_ready.connect(self._on_batch)
        worker.progress_ready.connect(self._on_progress)
        worker.search_finished.connect(self._on_search_finished)
        worker.search_canceled.connect(self._on_search_canceled)
        worker.search_failed.connect(self._on_search_failed)
        worker.finished.connect(self._on_search_thread_finished)
        self._sync_run_flags()
        self._update_run_badges()
        worker.start()

    def _execute_copy_run(self, run: TaskRun) -> None:
        worker = CopyWorker(
            run.payload["options"],
            self.database_path,
            self,
            task_id=run.task_id,
            task_name=run.payload.get("task_name", ""),
            automated=run.automated,
        )
        run.worker = worker
        worker.plan_ready.connect(self._on_copy_plan)
        worker.progress_ready.connect(self._on_copy_progress)
        worker.file_ready.connect(self._on_copy_file_result)
        worker.copy_finished.connect(self._on_copy_finished)
        worker.copy_failed.connect(self._on_copy_failed)
        worker.finished.connect(self._on_copy_thread_finished)
        self._sync_run_flags()
        self._update_run_badges()
        worker.start()

    def _mark_run_done(self, run: TaskRun) -> None:
        run.active = False
        run.canceled = bool(run.canceled or run.payload.get("canceled"))
        if run.page is not None:
            self._set_run_page_status(run, run.state)
        self._sync_run_flags()
        self._update_run_badges()

    @staticmethod
    def _set_run_page_status(run: TaskRun, state: str) -> None:
        hint = run.page.property("run_hint") if run.page is not None else None
        if isinstance(hint, QLabel):
            text = {
                "running": "运行中",
                "stopping": "停止中",
                "done": "已结束",
                "canceled": "已停止",
                "failed": "失败",
            }.get(state, "")
            hint.setText(text)
            hint.setVisible(bool(text))
        # 复制页标题旁的“正在复制…”徽章同样是状态，任务结束后必须收起，
        # 否则会把“已结束”和一个还在“正在复制”的标签同时显示出来。
        badge = run.page.property("run_badge") if run.page is not None else None
        if (
            isinstance(badge, QLabel)
            and run.page is not None
            and run.page.property("badge_is_status")
        ):
            badge_text = {
                "running": "正在复制…",
                "stopping": "正在停止…",
            }.get(state, "")
            badge.setText(badge_text)
            badge.setVisible(bool(badge_text))

    def _update_run_badges(self) -> None:
        if not hasattr(self, "_runs"):
            return
        self._update_result_tab_tools()
        if hasattr(self, "copy_results_tabs"):
            self._update_copy_tab_tools()
        # 标签底色跟着任务状态走：运行中淡绿、停止浅红、结束白色。
        states = {key: run.state for key, run in self._runs.items()}
        for tabs in (
            getattr(self, "results_tabs", None),
            getattr(self, "copy_results_tabs", None),
        ):
            if tabs is not None:
                tabs.set_states(states)
        if hasattr(self, "run_activity_label"):
            active = len(self._active_runs())
            if active:
                search = sum(1 for run in self._active_runs() if run.is_search)
                copy = active - search
                detail = []
                if search:
                    detail.append(f"搜索 {search}")
                if copy:
                    detail.append(f"复制 {copy}")
                self.run_activity_label.setText(
                    f"运行中的任务 {active} 个（{' · '.join(detail)}）"
                )
            else:
                self.run_activity_label.setText("")
            self.run_activity_label.setVisible(bool(active))

    def _show_run_menu(self) -> None:
        """点“运行中的任务”按钮：列出全部任务，点一项切到对应标签页。"""

        runs = sorted(
            self._runs.values(), key=lambda run: (not run.active, run.created_at)
        )
        menu = QMenu(self)
        if not runs:
            empty = menu.addAction("当前没有任务")
            empty.setEnabled(False)
        else:
            for run in runs:
                state = {
                    "running": "运行中",
                    "stopping": "停止中",
                    "done": "已结束",
                    "canceled": "已停止",
                    "failed": "失败",
                }.get(run.state, run.state)
                kind = "搜索" if run.is_search else "复制"
                action = menu.addAction(
                    f"{kind} · {_shorten(run.title, 30)} · {state}"
                )
                action.setToolTip(run.detail)
                action.triggered.connect(
                    lambda _checked=False, key=run.key: self._jump_to_run(key)
                )
        button = self.run_activity_label
        menu.exec(button.mapToGlobal(QPoint(0, button.height())))

    def _jump_to_run(self, key: str) -> None:
        """切到某个任务所在的标签页（搜索或复制）。"""

        run = self._runs.get(key)
        if run is None:
            return
        if run.is_search:
            self._show_tab("search")
            self._select_segment(self.search_segments, 1)
            self.results_tabs.show_page(key)
        else:
            self._show_tab("copy")
            self._select_segment(self.copy_segments, 1)
            self.copy_results_tabs.show_page(key)

    def _update_result_tab_tools(self) -> None:
        tabs = getattr(self, "results_tabs", None)
        if tabs is None or tabs.stop_button is None:
            return
        run = self._runs.get(tabs.current_key())
        tabs.stop_button.setEnabled(bool(run is not None and run.active))
        finished = any(
            item.kind == "search" and not item.active for item in self._runs.values()
        )
        tabs.clear_button.setEnabled(finished)

    def _update_copy_tab_tools(self) -> None:
        tabs = getattr(self, "copy_results_tabs", None)
        if tabs is None or tabs.stop_button is None:
            return
        run = self._runs.get(tabs.current_key())
        tabs.stop_button.setEnabled(bool(run is not None and run.active))
        finished = any(
            item.kind == "copy" and not item.active for item in self._runs.values()
        )
        tabs.clear_button.setEnabled(finished)

    def _set_results_placeholder_visible(self, visible: bool) -> None:
        self._sync_results_placeholder()

    def _sync_results_placeholder(self) -> None:
        """有任务时显示标签栏；没有任务时标签栏收起，只留浮动提示文字。

        标签栏里不放“占位标签页”，提示也不进页面布局：空状态只是一行
        居中文字，不会在页面上留下空白区域。
        """

        tabs = getattr(self, "results_tabs", None)
        if tabs is None:
            return
        tabs.update_empty_overlay()
        tabs.apply_tab_close_buttons()

    def _set_copy_placeholder_visible(self, visible: bool) -> None:
        self._sync_copy_placeholder()

    def _sync_copy_placeholder(self) -> None:
        tabs = getattr(self, "copy_results_tabs", None)
        if tabs is None:
            return
        tabs.update_empty_overlay()
        tabs.apply_tab_close_buttons()

    def _close_run(self, key: str, *, confirm: bool = True) -> None:
        """关闭标签页：正在运行的任务会先停止，再移除标签页。"""

        run = self._runs.get(key)
        if run is None:
            return
        if run.active:
            if run.closing:
                return
            if confirm:
                title = "停止搜索" if run.is_search else "停止复制"
                text = (
                    f"确定停止并关闭「{run.title}」吗？\n\n"
                    + (
                        "已得到的搜索结果会保存到“记录”页。"
                        if run.is_search
                        else "已复制的文件会保留，未完成文件的临时文件会被清理。"
                    )
                )
                if not self._confirm(title, text, "停止并关闭"):
                    return
            run.closing = True
            self._set_run_page_status(run, "stopping")
            # 根因修复：关闭标签页必须立即生效。此前这里只调用 worker.stop()
            # 就 return，依赖工作线程结束后的 finished 回调来移除标签页；
            # 一旦线程没有及时发 finished（扫描阻塞、信号丢失、对象被提前
            # deleteLater），标签页就永远关不掉，表现为“点叉没反应”。
            # 现在的做法：停 worker 后当场把任务标记为结束并从 _runs / 标签栏
            # 移除，用户看到的就是“点了就关”。worker 仍在后台安全收尾：
            # 它的各业务信号槽都经 _running_for() 检查 active，run 已移除时
            # 会直接返回，不会碰到已被 deleteLater 的页面。
            if run.worker is not None:
                try:
                    run.worker.stop()
                except Exception:
                    pass
            self.status_label.setText(f"已停止并关闭「{run.title}」")
            self._remove_run(key)
            return
        self._remove_run(key)

    def _on_result_tab_close_requested(self, key: str) -> None:
        self._close_run(key)

    def _on_copy_tab_close_requested(self, key: str) -> None:
        self._close_run(key)

    def _on_result_tab_closed(self, key: str) -> None:
        if key == "":
            return
        self._sync_run_flags()
        self._update_run_badges()
        self._refresh_active_result_view()

    def _on_copy_tab_closed(self, key: str) -> None:
        if key == "":
            return
        self._sync_run_flags()
        self._update_run_badges()
        run = self._current_copy_run()
        if run is not None:
            self._bind_current_copy_run(run)

    def _refresh_active_result_view(self) -> None:
        """当前标签页变化后刷新统计、条数、对比信息与占位文字。"""

        run = self._current_search_run()
        if run is not None:
            self._bind_current_search_run(run)
            return
        self._live_counts = self._empty_counts()
        self._viewing_record_id = None
        self._empty_message = ""
        self._update_counts()
        self._update_result_count()
        self._update_placeholder()
        self.comparison_label.setText(
            "尚未进行搜索。完成搜索后，这里会显示对比信息。"
        )

    def _remove_run(self, key: str) -> None:
        run = self._runs.pop(key, None)
        if run is None:
            return
        if run.is_search:
            self.results_tabs.remove(key, notify=False)
            self._sync_results_placeholder()
            self._refresh_active_result_view()
        else:
            self.copy_results_tabs.remove(key, notify=False)
            self._sync_copy_placeholder()
            current = self._current_copy_run()
            if current is not None:
                self._bind_current_copy_run(current)
        self._sync_run_flags()
        self._update_run_badges()
        self._set_copy_running(False)

    def _stop_current_result_run(self) -> None:
        key = self.results_tabs.current_key()
        if key:
            self._close_run(key)

    def _clear_finished_result_runs(self) -> None:
        for run in [item for item in self._runs.values() if not item.active]:
            self._remove_run(run.key)

    def _current_search_run(self) -> TaskRun | None:
        key = ""
        if hasattr(self, "results_tabs"):
            key = self.results_tabs.current_key()
        run = self._runs.get(key) if key else None
        if run is not None and run.is_search:
            return run
        return next((item for item in self._runs_of("search") if item.active), None)

    def _current_copy_run(self) -> TaskRun | None:
        key = ""
        if hasattr(self, "copy_results_tabs"):
            key = self.copy_results_tabs.current_key()
        run = self._runs.get(key) if key else None
        if run is not None and not run.is_search:
            return run
        return next((item for item in self._runs_of("copy") if item.active), None)

    def _activate_run(self, run: TaskRun) -> None:
        """把已经存在的任务标签页切到前台。"""

        if run.is_search:
            self._show_tab("results")
            self.results_tabs.show_page(run.key)
        else:
            self._show_tab("copy_results")
            self.copy_results_tabs.show_page(run.key)

    def _find_flagged_run(self, key: str) -> TaskRun | None:
        if not key:
            return None
        run = self._runs.get(key)
        if run is not None:
            return run
        # 兼容只保存了任务编号的旧引用。
        for item in self._runs.values():
            if item.task_id is not None and f"schedule-{item.task_id}" == key:
                return item
        return None

    def _find_task_run(self, task_id: int | None) -> TaskRun | None:
        if task_id is None:
            return None
        for run in self._runs.values():
            if run.automated and run.task_id == task_id:
                return run
        return None

    def _on_result_tab_changed(self, _index: int) -> None:
        run = self._runs.get(self.results_tabs.current_key())
        if run is not None:
            self._bind_current_search_run(run)
        self._update_result_tab_tools()

    def _bind_current_search_run(self, run: TaskRun) -> None:
        """把主界面上的“当前结果”指向某个搜索任务。"""

        if run.model is not None:
            self.results_model = run.model
        if run.table is not None:
            self.results_table = run.table
            self.results_table.setContextMenuPolicy(
                Qt.ContextMenuPolicy.CustomContextMenu
            )
            self.results_table.doubleClicked.connect(self._on_result_double_clicked)
        self._live_counts = dict(run.payload.get("counts") or self._empty_counts())
        self._viewing_record_id = run.payload.get("viewing_id")
        self._empty_message = str(run.payload.get("empty_message") or "")
        # 每张结果表按当前筛选按钮的条件过滤。
        was_filtering = self._filter_timer.isActive()
        self._filter_timer.stop()
        self.result_filter_bar.apply_to(self.results_model)
        if was_filtering:
            self._filter_timer.start()
        self._update_counts()
        self._update_result_count()
        self._update_placeholder()
        label = run.page.property("comparison_label") if run.page is not None else None
        if isinstance(label, QLabel):
            self.comparison_label.setText(label.text())

    # --------------------------------------------------------- tab pages ---
    def _create_search_run_page(self, run: TaskRun) -> QWidget:
        options: SearchOptions = run.payload["options"]
        page = PlainPage()
        page_layout = page.layout
        page.setProperty("run_key", run.key)
        title = f"{'定时 ' if run.automated else ''}{_shorten(display_query(options.term), 26)}"
        header, title_label, badge, hint_label = result_header(
            title,
            automated=run.automated,
            badge_text="共 0 条",
            hint="运行中" if run.active else "",
        )
        page.setProperty("run_title_label", title_label)
        page.setProperty("run_badge", badge)
        page.setProperty("run_hint", hint_label)
        page_layout.addLayout(header)

        model = ResultsTableModel(self)
        model.set_search_root(options.root)
        model.set_rows([])
        model.set_hierarchy(self.hierarchy_checkbox.isChecked())
        table = ResultsView()
        table.setModel(model)
        configure_result_table(table)
        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(self._show_result_context_menu)
        table.doubleClicked.connect(self._on_result_double_clicked)
        page_layout.addWidget(table, 1)

        label = QLabel("")
        label.setObjectName("ComparisonLabel")
        label.setWordWrap(True)
        page.setProperty("comparison_label", label)
        # 不再显示对比说明，但必须挂到布局里以获得父对象、避免被回收；
        # 隐藏的控件不参与布局计算，因此不会在结果表上方留下空白行。
        page_layout.addWidget(label)
        label.setVisible(False)
        run.model = model
        run.table = table
        return page

    def _create_copy_run_page(self, run: TaskRun) -> QWidget:
        options: CopyOptions = run.payload["options"]
        page = PlainPage()
        page_layout = page.layout
        page.setProperty("run_key", run.key)
        header, title_label, badge_label, hint_label = result_header(
            f"{'定时 ' if run.automated else ''}{_shorten(run.title, 30)}",
            automated=run.automated,
            badge_text="正在复制…" if run.active else "",
            hint="运行中" if run.active else "",
        )
        page_layout.addLayout(header)
        # 这个徽章是任务状态（不是条数），任务结束后要能收起。
        page.setProperty("run_badge", badge_label)
        page.setProperty("badge_is_status", True)

        # 进度区三段一行一个：扫描 / 整体复制 / 单个文件。
        progress_layout = page_layout

        def add_progress_block(
            name: str,
            phase_text: str,
            bar_name: str,
            *,
            indeterminate: bool = False,
            fixed_phase_width: int = 96,
        ) -> tuple[QLabel, StableLabel, QProgressBar]:
            """一行：阶段文字 + 计数 + 进度条（条目少，矮窗口也放得下）。"""

            phase = QLabel(phase_text)
            phase.setObjectName("CopyPhaseLabel")
            phase.setFixedWidth(fixed_phase_width)
            counters = StableLabel("")
            # 进度计数是实时数据，独立命名以免被说明文字清理掉。
            counters.setObjectName("CopyCounters")
            counters.setAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            counters.setMinimumWidth(150)
            # 窗口变窄时先压缩文字、后压缩进度条：进度条本身不会再被压没。
            counters.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
            )
            row = QHBoxLayout()
            row.setSpacing(10)
            row.addWidget(phase)
            row.addWidget(counters, 1)
            bar = QProgressBar()
            # 控件自身的 objectName 决定样式（CopyProgress 两段进度条），
            # 页面属性名（scan_progress_bar / progress_bar）只用于取值。
            bar.setObjectName("CopyProgress")
            bar.setRange(0, 0 if indeterminate else 100)
            bar.setValue(0)
            bar.setTextVisible(True)
            bar.setAlignment(Qt.AlignmentFlag.AlignCenter)
            # 进度条只按固定高度占位，宽度由行内拉伸决定（不会被文字挤没）。
            bar.setMinimumWidth(180)
            bar.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
            )
            row.addWidget(bar, 2)
            progress_layout.addLayout(row)
            page.setProperty(name, counters)
            page.setProperty(bar_name, bar)
            return phase, counters, bar

        scan_phase, scan_counters, scan_bar = add_progress_block(
            "scan_counters_label",
            "正在扫描源文件夹" if run.active else "等待扫描",
            "scan_progress_bar",
            indeterminate=run.active,
        )
        copy_phase, copy_counters, copy_bar = add_progress_block(
            "counters_label",
            "等待开始",
            "progress_bar",
        )
        # 单个文件的进度：一个文件夹里有很多文件时，逐个显示当前文件的复制进度。
        # 同一行放“当前文件路径”，省下一整行的高度。
        file_phase = QLabel("单个文件")
        file_phase.setObjectName("CopyPhaseLabel")
        file_phase.setFixedWidth(96)
        file_counters = StableLabel("")
        file_counters.setObjectName("CopyFileCounters")
        file_counters.setMinimumWidth(150)
        file_counters.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        file_counters.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        current_label = StableLabel("")
        current_label.setObjectName("CopyCurrent")
        current_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        file_bar = QProgressBar()
        file_bar.setObjectName("CopyFileProgress")
        file_bar.setRange(0, 100)
        file_bar.setValue(0)
        file_bar.setTextVisible(True)
        file_bar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        file_bar.setMinimumWidth(260)
        file_bar.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        file_head = QHBoxLayout()
        file_head.setSpacing(10)
        file_head.addWidget(file_phase)
        file_head.addWidget(current_label, 1)
        file_head.addWidget(file_bar, 2)
        file_head.addWidget(file_counters)
        progress_layout.addLayout(file_head)

        speed_label = StableLabel("")
        speed_label.setObjectName("CopySpeed")
        speed_label.setMinimumWidth(200)
        speed_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        # 速度行固定区里放不下时宁可缩小高度，也不要挤掉进度条。
        speed_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        progress_layout.addWidget(speed_label)

        log_table = QTableWidget(0, 4)
        log_table.setObjectName("CopyLogTable")
        log_table.setHorizontalHeaderLabels(("状态", "文件", "目标", "说明"))
        log_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        log_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        log_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        log_table.setAlternatingRowColors(True)
        log_table.setShowGrid(False)
        log_table.verticalHeader().setVisible(False)
        log_table.verticalHeader().setDefaultSectionSize(28)
        log_table.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        # 矮窗口下让进度区优先显示：日志表自己带滚动条，可以通过页面滚动
        # 区查看，不需要把最小高度压到 60px（那会让 400px 的列表高度失效）。
        log_table.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        log_header = log_table.horizontalHeader()
        log_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        log_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        log_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        log_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        log_table.setColumnWidth(0, 56)
        log_table.setColumnWidth(3, 150)
        # 日志列表：至少 400px 高、只上下滑动、文件名完整显示。
        configure_table_list(log_table, name_columns=(1,))
        log_table.doubleClicked.connect(self._open_selected_copy_result)
        enable_kinetic_scrolling(log_table)
        page_layout.addWidget(log_table, 1)

        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        pause_button = QPushButton("暂停")
        pause_button.setObjectName("GhostButton")
        pause_button.setEnabled(run.active)
        pause_button.clicked.connect(lambda: self._toggle_run_pause(run.key))
        open_button = QPushButton("打开目标文件夹")
        open_button.setObjectName("GhostButton")
        open_button.clicked.connect(
            lambda: self._open_path(options.destination, "无法打开目标文件夹")
        )
        hint = StableLabel(
            "复制开始后，这里会显示每个文件的处理结果。"
            if not run.active
            else ""
        )
        hint.setObjectName("HintLabel")
        bottom.addWidget(pause_button)
        bottom.addWidget(open_button)
        bottom.addWidget(hint, 1)
        page_layout.addLayout(bottom)

        page.setProperty("run_title_label", title_label)
        page.setProperty("run_badge", badge_label)
        page.setProperty("run_hint", hint_label)
        page.setProperty("scan_phase_label", scan_phase)
        page.setProperty("scan_counters_label", scan_counters)
        page.setProperty("scan_progress_bar", scan_bar)
        page.setProperty("phase_label", copy_phase)
        page.setProperty("counters_label", copy_counters)
        page.setProperty("progress_bar", copy_bar)
        page.setProperty("file_phase_label", file_phase)
        page.setProperty("file_counters_label", file_counters)
        page.setProperty("file_progress_bar", file_bar)
        page.setProperty("current_label", current_label)
        page.setProperty("speed_label", speed_label)
        page.setProperty("log_table", log_table)
        page.setProperty("log_hint", hint)
        page.setProperty("pause_button", pause_button)
        page.setProperty("rows", [])
        return page

    def _run_page_widget(self, page: QWidget | None, name: str):
        if page is None:
            return None
        return page.property(name)

    def _set_copy_page_label(
        self, page: QWidget, name: str, text: str
    ) -> None:
        widget = page.property(name)
        if widget is not None:
            widget.setText(text)

    # ------------------------------------------------------- search runs ---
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
        # 多个搜索可以同时进行：每次搜索开一个新标签页，互不影响。
        root = normalize_root_path(self.root_edit.text())
        if not root or not os.path.isdir(root):
            self._show_warning(
                "无法开始搜索",
                "请选择一个存在且可访问的文件夹作为搜索目录。",
            )
            self._show_tab("settings")
            self.root_edit.setFocus()
            return
        self.root_edit.setText(root)

        term = self.query_edit.text().strip()
        if not term:
            self._show_warning("无法开始搜索", "请输入文件名或文件夹名关键字。")
            self._show_tab("settings")
            self.query_edit.setFocus()
            return

        options = self._current_options()
        try:
            QueryMatcher(options)
        except SearchError as exc:
            self._show_warning("无法开始搜索", str(exc))
            self._show_tab("settings")
            self.query_edit.setFocus()
            return

        self._save_settings()
        self.notice_bar.setVisible(False)
        run = self._register_run(
            TaskRun(
                key=self._new_run_key("search", automated=False),
                kind="search",
                automated=False,
                title="",
                created_at=time.time(),
                detail=(
                    f"手动搜索\n关键字：{display_query(options.term)}\n"
                    f"目录：{options.root}\n"
                    f"匹配方式：{options.match_mode}"
                    f"{'，区分大小写' if options.case_sensitive else ''}\n"
                    "关闭标签页会停止这次搜索"
                ),
                payload={
                    "options": options,
                    "merge_history": self.merge_history_checkbox.isChecked(),
                    "counts": self._empty_counts(),
                    "empty_message": "正在搜索，请稍候...",
                },
            )
        )
        run.title = _shorten(display_query(options.term), 26)
        self._run_page(run)
        self.status_label.setText(f"正在准备搜索「{run.title}」...")
        self._bind_current_search_run(run)
        self._show_tab("results")
        self.progress_bar.setVisible(True)
        self._update_history_actions()
        self._execute_search_run(run)

    def stop_search(self) -> None:
        run = self._current_search_run()
        if run is None or not run.active:
            return
        if run.closing:
            return
        run.closing = True
        self._set_run_page_status(run, "stopping")
        run.worker.stop()
        self.status_label.setText("正在停止搜索并保存已有结果，请稍候...")
        self._update_result_tab_tools()

    def _on_baseline_ready(self, bundle) -> None:
        run = self._running_for(self.sender())
        if run is None:
            return
        if bundle.records:
            text = self._describe_baseline_records(bundle.records)
        else:
            text = (
                "没有找到可对比的同关键字历史记录。本次结果将保存为首次记录，"
                "后续相同目录和关键字的搜索会显示文件变化。"
            )
        label = run.page.property("comparison_label") if run.page is not None else None
        if isinstance(label, QLabel):
            label.setText(text)
        if self._current_search_run() is run:
            self.comparison_label.setText(text)

    def _on_batch(self, rows) -> None:
        run = self._running_for(self.sender())
        if run is None or run.model is None or not rows:
            return
        run.model.append_rows(rows)
        # 名称列随内容变宽：新结果里有更长的文件名时立即撑开，不省略。
        if run.table is not None:
            fit_name_columns_after_model_change(run.table)
        counts = run.payload.setdefault("counts", self._empty_counts())
        for row in rows:
            counts[row.status.value] += 1
            counts["total"] += 1
        if self._current_search_run() is run:
            self._live_counts = dict(counts)
            self._update_counts()
            self._update_result_count()
            self._update_placeholder()

    def _on_progress(self, payload) -> None:
        run = self._running_for(self.sender())
        if run is None:
            return
        stats = payload["stats"]
        parts = [
            f"正在搜索：已扫描 {stats.dirs_scanned:,} 个文件夹、{stats.files_scanned:,} 个文件",
            f"匹配 {stats.matched:,} 项",
            f"用时 {format_duration(stats.elapsed_ms)}",
        ]
        if stats.errors:
            parts.append(f"跳过 {stats.errors:,} 个无法访问的位置")
        if run.automated:
            self.schedule_status_label.setText(
                f"「{run.title}」" + "，".join(parts) + "。"
            )
        elif self._current_search_run() is run:
            self.status_label.setText("，".join(parts) + "。")

    def _on_search_finished(self, summary: SearchSummary) -> None:
        self._finish_search_ui(summary, canceled=False)

    def _on_search_canceled(self, summary: SearchSummary) -> None:
        self._finish_search_ui(summary, canceled=True)

    def _finish_search_ui(self, summary: SearchSummary, canceled: bool) -> None:
        run = self._running_for(self.sender())
        if run is None:
            return
        run.plan["terminal"] = True
        run.payload["canceled"] = bool(canceled)
        counts = {
            "first": summary.counts.get("first", 0),
            "new": summary.counts.get("new", 0),
            "deleted": summary.counts.get("deleted", 0),
            "modified": summary.counts.get("modified", 0),
            "unchanged": summary.counts.get("unchanged", 0),
            "total": summary.counts.get("total", 0),
        }
        run.payload["counts"] = counts
        run.payload["viewing_id"] = summary.record_id
        run.payload["empty_message"] = (
            "搜索已取消，没有已保存的结果"
            if canceled
            else (
                "没有找到匹配的文件"
                if not summary.options.folders_only
                else "没有找到匹配的文件夹"
            )
        )
        if run.payload.get("baseline_id") is None:
            run.payload["baseline_id"] = summary.record_id
        if run.table is not None:
            run.table.setSortingEnabled(True)
            run.table.sortByColumn(
                3 if self.hierarchy_checkbox.isChecked() else 0,
                Qt.SortOrder.AscendingOrder,
            )
            # 全部结果到齐后按最长文件名再撑一次名称列。
            fit_name_columns_after_model_change(run.table)
        # 标签标题带结果条数与变化统计，多任务同时运行时一眼能分辨。
        label = f"{'定时 ' if run.automated else ''}{_shorten(summary.options.term, 22)}"
        if canceled:
            label += " · 已停止"
        else:
            label += f" · {summary.counts.get('total', 0):,} 条"
            for key, text in TAB_COUNT_KEYS:
                value = summary.counts.get(key, 0)
                if value:
                    label += f" {text}{value}"
        # 运行中的任务才带“运行中”；结束后标签标题不再保留这个后缀。
        run.plan["active"] = False
        self.results_tabs.set_title(run.key, label, run.detail)
        badge = run.page.property("run_badge") if run.page is not None else None
        if isinstance(badge, QLabel):
            badge.setText(
                f"共 {summary.counts.get('total', 0):,} 条"
                + (" · 已停止" if canceled else "")
            )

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
        label_widget = run.page.property("comparison_label") if run.page is not None else None
        if isinstance(label_widget, QLabel):
            label_widget.setText(baseline_text)
        current = self._current_search_run() is run
        if current:
            self._live_counts = dict(counts)
            self._viewing_record_id = summary.record_id
            self._empty_message = run.payload["empty_message"]
            self.comparison_label.setText(baseline_text)
            self._update_counts()
            self._update_result_count()
            self._update_placeholder()

        stats = summary.stats
        if canceled:
            status = (
                f"「{run.title}」搜索已停止，用时 {summary.duration_text}；"
                f"已扫描 {stats.dirs_scanned:,} 个文件夹、{stats.files_scanned:,} 个文件；"
                f"已保存 {summary.counts.get('total', 0):,} 条部分结果。"
            )
        else:
            status = (
                f"「{run.title}」搜索完成，用时 {summary.duration_text}；"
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
        if run.automated:
            self._on_task_finished(summary, run)

    def _on_search_failed(self, message: str) -> None:
        run = self._running_for(self.sender())
        if run is None:
            return
        run.payload["failed"] = True
        self.results_tabs.set_title(run.key, f"{_shorten(run.title, 22)} · 失败", run.detail)
        label = run.page.property("comparison_label") if run.page is not None else None
        if isinstance(label, QLabel):
            label.setText("搜索未完成，未生成可对比的历史记录。")
        badge = run.page.property("run_badge") if run.page is not None else None
        if isinstance(badge, QLabel):
            badge.setText("失败")
        if self._current_search_run() is run:
            self._empty_message = "搜索未完成"
            self._update_placeholder()
            self.comparison_label.setText("搜索未完成，未生成可对比的历史记录。")
        self.status_label.setText(f"「{run.title}」搜索未完成。")
        if run.automated:
            self._on_task_failed(message, run)
        else:
            self._show_error("搜索失败", message)

    def _on_search_thread_finished(self) -> None:
        worker = self.sender()
        run = self._run_for_worker(worker)
        if run is None:
            if worker is not None and worker.parent() is self:
                try:
                    worker.wait(5000)
                except Exception:
                    pass
                worker.deleteLater()
            return
        self._mark_run_done(run)
        if not run.plan.get("terminal") and not run.payload.get("failed"):
            # 没有收到终态信号（异常退出）：标签仍需标记为结束。
            if self.results_tabs.index_of(run.key) >= 0:
                self.results_tabs.set_title(
                    run.key, f"{_shorten(run.title, 22)} · 已结束", run.detail
                )
        self._set_run_page_status(run, run.state)
        if run.automated:
            self._refresh_scheduled_tasks()
            self._refresh_scheduled_task_runs()
        if run.closing:
            self._remove_run(run.key)
        # 底部那条不确定态进度线只在搜索进行时显示；搜索结束后此前一直
        # 留着，会让整个程序看起来永远在“忙”。仍有并行搜索时才保留。
        if not any(item.is_search and item.active for item in self._runs.values()):
            self.progress_bar.setVisible(False)
        self._update_history_actions()
        if self._current_search_run() is run:
            self._update_placeholder()
        if worker is not None:
            # finished 信号到达时线程已接近结束；显式等待线程真正退出，
            # 避免在线程仍在收尾时销毁 QThread 对象触发访问冲突（闪退）。
            try:
                worker.wait(5000)
            except Exception:
                pass
            worker.deleteLater()
        self._sync_run_flags()
        self._update_task_buttons()
        self._update_run_badges()

    def _set_search_inputs_enabled(self, enabled: bool) -> None:
        # 搜索参数不再因为某个任务运行而锁定：可以随时再开一个新的搜索。
        for widget in (
            self.root_edit,
            self.query_edit,
            self.mode_combo,
            self.target_combo,
            self.case_checkbox,
            self.hidden_checkbox,
            self.folders_checkbox,
        ):
            widget.setEnabled(True)
        self.search_button.setEnabled(True)
        self.browse_button.setEnabled(True)
        if hasattr(self, "stop_button"):
            active = any(item.is_search and item.active for item in self._runs.values())
            self.stop_button.setEnabled(active)

    # ------------------------------------------------------- scheduled tasks ---
    # ------------------------------------------------------------ quiet hours ---
    def _refresh_quiet_periods(self, select_id: int | None = None) -> None:
        try:
            periods = self.database.list_quiet_periods()
        except Exception as exc:
            self._show_error("读取免打扰时段失败", str(exc))
            return
        self._quiet_periods = {period.id: period for period in periods}
        if hasattr(self, "quiet_table"):
            table = self.quiet_table
            previous = select_id
            if previous is None:
                selected = self._selected_quiet_period()
                previous = selected.id if selected is not None else None
            table.blockSignals(True)
            table.setRowCount(0)
            target_row: int | None = None
            for period in periods:
                row = table.rowCount()
                table.insertRow(row)
                start_item = QTableWidgetItem(format_minutes(period.start_minute))
                start_item.setTextAlignment(
                    Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
                )
                start_item.setData(Qt.ItemDataRole.UserRole, period.id)
                end_item = QTableWidgetItem(format_minutes(period.end_minute))
                end_item.setTextAlignment(
                    Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
                )
                status_item = QTableWidgetItem(
                    "启用" if period.enabled else "已停用"
                )
                status_item.setForeground(
                    QColor("#15803D" if period.enabled else "#94A3B8")
                )
                status_item.setTextAlignment(
                    Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
                )
                table.setItem(row, 0, start_item)
                table.setItem(row, 1, end_item)
                table.setItem(row, 2, status_item)
                if previous == period.id:
                    target_row = row
            table.blockSignals(False)
            if target_row is not None:
                table.selectRow(target_row)
            elif periods and table.currentRow() < 0:
                table.selectRow(0)
            enabled = sum(1 for period in periods if period.enabled)
            self.quiet_state_badge.setText(
                f"{len(periods)} 个时段 · 启用 {enabled} 个"
                if periods
                else "未设置"
            )
        self._fit_quiet_table()
        self._update_quiet_actions()
        self._update_quiet_state_label()

    def _selected_quiet_period(self) -> QuietPeriodRecord | None:
        if not hasattr(self, "quiet_table"):
            return None
        row = self.quiet_table.currentRow()
        if row < 0:
            return None
        item = self.quiet_table.item(row, 0)
        if item is None:
            return None
        try:
            return self._quiet_periods.get(int(item.data(Qt.ItemDataRole.UserRole)))
        except (TypeError, ValueError):
            return None

    def _update_quiet_actions(self) -> None:
        if not hasattr(self, "quiet_toggle_button"):
            return
        period = self._selected_quiet_period()
        self.quiet_toggle_button.setEnabled(period is not None)
        self.quiet_delete_button.setEnabled(period is not None)
        self.quiet_toggle_button.setText(
            "启用选中" if period is not None and not period.enabled else "停用选中"
        )

    def _on_add_quiet_period(self) -> None:
        start = self.quiet_start_edit.time()
        end = self.quiet_end_edit.time()
        start_minute = start.hour() * 60 + start.minute()
        end_minute = end.hour() * 60 + end.minute()
        for period in self._quiet_periods.values():
            if (
                period.start_minute == start_minute
                and period.end_minute == end_minute
            ):
                self._show_info(
                    "时段已存在",
                    f"{format_minutes(start_minute)} - {format_minutes(end_minute)} "
                    "已经在列表中。",
                )
                return
        try:
            period_id = self.database.add_quiet_period(start_minute, end_minute)
        except Exception as exc:
            self._show_error("添加免打扰时段失败", str(exc))
            return
        self._refresh_quiet_periods(select_id=period_id)
        self.status_label.setText(
            f"已添加免打扰时段 {format_minutes(start_minute)} - "
            f"{format_minutes(end_minute)}。"
        )

    def _on_delete_quiet_period(self) -> None:
        period = self._selected_quiet_period()
        if period is None:
            return
        text = (
            f"确定删除免打扰时段 {format_minutes(period.start_minute)} - "
            f"{format_minutes(period.end_minute)} 吗？"
        )
        if not self._confirm("删除免打扰时段", text, "删除"):
            return
        try:
            self.database.delete_quiet_period(period.id)
        except Exception as exc:
            self._show_error("删除免打扰时段失败", str(exc))
            return
        self._refresh_quiet_periods()
        self.status_label.setText("免打扰时段已删除。")

    def _on_toggle_quiet_period(self) -> None:
        period = self._selected_quiet_period()
        if period is None:
            return
        try:
            self.database.set_quiet_period_enabled(period.id, not period.enabled)
        except Exception as exc:
            self._show_error("修改免打扰时段失败", str(exc))
            return
        self._refresh_quiet_periods(select_id=period.id)
        self.status_label.setText(
            "免打扰时段已启用。" if not period.enabled else "免打扰时段已停用。"
        )

    def _active_quiet_period(self) -> QuietPeriodRecord | None:
        now = datetime.now()
        moment = now.hour * 60 + now.minute
        for period in self._quiet_periods.values():
            if not period.enabled:
                continue
            if quiet_time(((period.start_minute, period.end_minute),), moment):
                return period
        return None

    def _is_quiet_now(self) -> bool:
        return self._active_quiet_period() is not None

    def _update_quiet_state_label(self) -> None:
        if not hasattr(self, "quiet_state_label"):
            return
        period = self._active_quiet_period()
        if period is not None:
            self.quiet_state_label.setText(
                f"当前处于免打扰时段：{format_minutes(period.start_minute)} - "
                f"{format_minutes(period.end_minute)}，定时任务照常执行，但不弹出提醒。"
            )
        elif self._quiet_periods:
            self.quiet_state_label.setText(
                "当前不在免打扰时段，定时任务发现变化时会正常弹出 Windows 通知。"
            )
        else:
            self.quiet_state_label.setText(
                "尚未设置免打扰时段，所有定时任务通知都会正常显示。"
            )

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
        now = datetime.now().astimezone()
        if task.start_at:
            try:
                start = datetime.fromisoformat(task.start_at)
                if start.tzinfo is None:
                    start = start.astimezone()
                if now < start:
                    return False
            except (TypeError, ValueError):
                pass
        base = task.last_run_at or task.created_at
        try:
            moment = datetime.fromisoformat(base)
        except (TypeError, ValueError):
            return True
        if moment.tzinfo is None:
            moment = moment.astimezone()
        return now >= moment + timedelta(
            minutes=max(1, task.interval_minutes)
        )

    @staticmethod
    def _copy_task_due(task: CopyTaskRecord) -> bool:
        if not task.schedule_enabled:
            return False
        now = datetime.now().astimezone()
        if task.start_at:
            try:
                start = datetime.fromisoformat(task.start_at)
                if start.tzinfo is None:
                    start = start.astimezone()
                if now < start:
                    return False
            except (TypeError, ValueError):
                pass
        base = task.last_run_at or task.created_at
        try:
            moment = datetime.fromisoformat(base)
        except (TypeError, ValueError):
            return True
        if moment.tzinfo is None:
            moment = moment.astimezone()
        return now >= moment + timedelta(
            minutes=max(1, task.interval_minutes)
        )

    def _check_due_tasks(self) -> None:
        self._update_quiet_state_label()
        self._check_due_search_tasks()
        self._check_due_copy_tasks()

    def _check_due_search_tasks(self) -> None:
        # 每个任务各自检查：只要该任务没有在运行，就按间隔单独触发，
        # 不再因为别的任务在跑而整体暂停。
        try:
            tasks = self.database.list_scheduled_tasks()
        except Exception:
            return
        for task in tasks:
            if self._find_task_run(task.id) is not None:
                continue
            if self._task_due(task):
                self._run_task(task)

    def _check_due_copy_tasks(self) -> None:
        try:
            copy_tasks = self.database.list_copy_tasks()
        except Exception:
            return
        for task in copy_tasks:
            if self._find_task_run(task.id) is not None:
                continue
            if self._copy_task_due(task):
                self._start_copy(task, automated=True)

    def _refresh_scheduled_tasks(self, select_id: int | None = None) -> None:
        try:
            tasks = self.database.list_scheduled_tasks()
        except Exception as exc:
            self._notify_status(f"读取定时任务失败：{exc}")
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
            query_text = display_query(task.query)
            task_item = QTableWidgetItem(f"{query_text} · {scope}")
            task_item.setData(Qt.ItemDataRole.UserRole, task.id)
            task_item.setToolTip(
                f"任务 #{task.id}\n"
                f"关键词：{query_text}\n搜索目录：{task.root}\n"
                f"搜索范围：{scope}\n"
                f"开始执行：{display_datetime(task.start_at) if task.start_at else '立即'}\n"
                f"关联历史记录："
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
                "有绑定时只与这一条具体的历史记录对比；未绑定时与最新匹配记录对比。"
            )
            directory_item = QTableWidgetItem(task.root)
            directory_item.setToolTip(task.root)
            interval_item = QTableWidgetItem(f"{task.interval_minutes} 分钟")
            interval_item.setTextAlignment(
                Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter
            )
            if task.start_at:
                start_text = display_datetime(task.start_at)
                try:
                    start_moment = datetime.fromisoformat(task.start_at)
                    if start_moment.tzinfo is None:
                        start_moment = start_moment.astimezone()
                    if start_moment > datetime.now().astimezone():
                        start_text += "（待开始）"
                except (TypeError, ValueError):
                    pass
            else:
                start_text = "立即"
            start_item = QTableWidgetItem(start_text)
            start_item.setTextAlignment(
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
                    start_item,
                    last_item,
                    status_item,
                )
            ):
                table.setItem(row, column, item)
            if previous == task.id:
                table.selectRow(row)
        table.blockSignals(False)

        self._update_schedule_badge()
        # 先切换“搜索任务 / 复制任务”子页，再设置任务列表的占位，避免在
        # 未显示的子页里调用 setCurrentWidget。
        self.schedule_stack.setCurrentIndex(
            1 if self._schedule_category == "copy" else 0
        )
        # 空仓提示文字已移除，没有任务时直接显示空表格（列头仍在），
        # 比留一整块白板更有信息量。
        self.schedule_page_stack.setCurrentWidget(self.schedule_list)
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
        # 每个定时任务各自独立运行：只锁住正在执行的那一个任务的操作按钮。
        busy = task is not None and self._find_task_run(task.id) is not None
        for button in (
            self.schedule_run_button,
            self.schedule_toggle_button,
            self.schedule_delete_button,
            self.schedule_apply_interval_button,
            self.schedule_edit_button,
        ):
            button.setEnabled(has_task and not busy)
        self.schedule_new_button.setEnabled(True)
        self.schedule_history_button.setEnabled(
            self._selected_history_id() is not None
        )
        if task is not None:
            self.schedule_toggle_button.setText("停用" if task.enabled else "启用")
        else:
            self.schedule_toggle_button.setText("停用")
        if hasattr(self, "schedule_run_button"):
            self.schedule_run_button.setText(
                "运行中…" if busy else "立即执行"
            )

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
            f"定时任务「{display_query(task.query)}」已改为每 "
            f"{self.schedule_interval_spin.value()} 分钟执行。"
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
            f"关键字：{_shorten(display_query(task.query), 50)}\n"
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

    def _same_task_options(
        self, task: ScheduledTaskRecord, options: SearchOptions
    ) -> bool:
        return (
            path_key(normalize_root_path(task.root))
            == path_key(normalize_root_path(options.root))
            and task.query == options.term
            and task.match_mode == options.match_mode
            and task.case_sensitive == options.case_sensitive
            and task.include_hidden == options.include_hidden
            and task.include_folders == options.include_folders
            and task.folders_only == options.folders_only
        )

    def _same_record_options(
        self, record: SearchRecordSummary, options: SearchOptions
    ) -> bool:
        return (
            path_key(normalize_root_path(record.root))
            == path_key(normalize_root_path(options.root))
            and record.query == options.term
            and record.match_mode == options.match_mode
            and record.case_sensitive == options.case_sensitive
            and record.include_hidden == options.include_hidden
            and record.include_folders == options.include_folders
            and record.folders_only == options.folders_only
        )

    def _on_schedule_new(self) -> None:
        initial: SearchOptions | None = None
        try:
            if self.root_edit.text().strip() and self.query_edit.text().strip():
                initial = self._current_options()
        except Exception:
            initial = None
        picker = HistoryTemplateDialog(self, self.database, task_type="search")
        if picker.exec() != QDialog.DialogCode.Accepted:
            return
        template = picker.chosen()
        dialog = ScheduledTaskDialog(
            self,
            initial=initial,
            template=template,
            link_template=picker.link_source(),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dialog.values()
        try:
            task_id = self.database.create_scheduled_task(
                values["options"],
                interval_minutes=values["interval_minutes"],
                source_search_id=values["source_search_id"],
                start_at=values["start_at"],
                enabled=values["enabled"],
                task_type=values["task_type"],
                options_snapshot=values["options_snapshot"],
                template_fingerprint=values["template_fingerprint"],
            )
        except Exception as exc:
            self._show_error("创建定时任务失败", str(exc))
            return
        self._refresh_scheduled_tasks(select_id=task_id)
        self._show_tab("schedule")
        start_text = (
            f"，首次执行时间 {display_datetime(values['start_at'])}"
            if values["start_at"]
            else "，立即生效"
        )
        origin = f"（模板：{template.title}）" if template is not None else ""
        self.status_label.setText(
            f"已创建定时任务「{display_query(values['options'].term)}」{origin}"
            f"，每 {values['interval_minutes']} 分钟执行{start_text}。"
        )

    def _on_schedule_edit(self) -> None:
        task = self._selected_scheduled_task()
        if task is None:
            return
        dialog = ScheduledTaskDialog(self, task=task)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dialog.values()
        options: SearchOptions = values["options"]
        # 参数变了就断开弱引用；指纹始终按新参数重算，baseline 运行时重解析。
        source_search_id = (
            task.source_search_id
            if self._same_task_options(task, options)
            else None
        )
        try:
            self.database.update_scheduled_task(
                task.id,
                options,
                interval_minutes=values["interval_minutes"],
                start_at=values["start_at"],
                enabled=values["enabled"],
                source_search_id=source_search_id,
                options_snapshot=values["options_snapshot"],
                template_fingerprint=values["template_fingerprint"],
            )
        except Exception as exc:
            self._show_error("修改定时任务失败", str(exc))
            return
        self._refresh_scheduled_tasks(select_id=task.id)
        self._show_tab("schedule")
        self.status_label.setText(
            f"定时任务「{display_query(options.term)}」已保存。"
        )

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
        dialog = ScheduledTaskDialog(self, record=record)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dialog.values()
        options: SearchOptions = values["options"]
        source_search_id = (
            record.id if self._same_record_options(record, options) else None
        )
        try:
            task_id = self.database.create_scheduled_task(
                options,
                interval_minutes=values["interval_minutes"],
                source_search_id=source_search_id,
                start_at=values["start_at"],
                enabled=values["enabled"],
                task_type=values["task_type"],
                options_snapshot=values["options_snapshot"],
                template_fingerprint=values["template_fingerprint"],
            )
        except Exception as exc:
            self._show_error("创建定时任务失败", str(exc))
            return
        self._refresh_scheduled_tasks(select_id=task_id)
        self._show_tab("schedule")
        self.status_label.setText(
            f"已为搜索记录 #{record.id} 创建定时任务"
            f"「{display_query(options.term)}」，每 {values['interval_minutes']} 分钟执行。"
        )

    def _on_schedule_run_now(self) -> None:
        task = self._selected_scheduled_task()
        if task is not None:
            self._run_task(task)

    def _run_task(self, task: ScheduledTaskRecord) -> None:
        # 同一个定时任务不重复启动；其它任务（手动搜索、别的定时任务）不影响它。
        existing = self._find_task_run(task.id)
        if existing is not None and existing.active:
            self._activate_run(existing)
            self.schedule_status_label.setText(
                f"任务 #{task.id} 正在运行，已切换到它的结果标签页。"
            )
            return
        # A task created outside the visible flow may not be in the table cache
        # yet; fetch it so its run record and status are always saved.
        if task.id not in self._scheduled_tasks:
            try:
                stored = self.database.get_scheduled_task(task.id)
            except Exception:
                stored = None
            if stored is not None:
                task = stored
                self._scheduled_tasks[task.id] = task
        options = task.options()
        if not options.root or not os.path.isdir(options.root):
            self._mark_task_failure(task, f"搜索目录不存在：{options.root}")
            return
        # 运行时按“弱引用 → 参数指纹 → 最新匹配”解析 baseline；
        # 关联的历史记录被删除时任务不会失效。
        try:
            baseline_id = self.database.resolve_task_baseline(task)
        except Exception:
            baseline_id = None
        try:
            QueryMatcher(options)
        except SearchError as exc:
            self._mark_task_failure(task, str(exc))
            return

        self.schedule_status_label.setText(
            f"正在执行任务 #{task.id}「{display_query(task.query)}」…"
        )
        # 定时任务执行：结果写成 source=schedule 的独立快照，
        # 不受“合并相同目录与关键字的搜索记录”开关影响。
        # 同一个定时任务始终复用同一个结果标签页：每次运行都会把上一次的
        # 结果清掉、在原标签页里显示本次结果，而不是越开越多。
        run = self._find_task_run(task.id)
        if run is None:
            run = self._register_run(
                TaskRun(
                    key=self._new_run_key("search", automated=True),
                    kind="search",
                    automated=True,
                    title="",
                    created_at=time.time(),
                    detail=(
                        f"定时任务 #{task.id}\n关键字：{display_query(task.query)}\n"
                        f"目录：{options.root}\n间隔：每 {task.interval_minutes} 分钟\n"
                        "关闭标签页会停止这次定时任务"
                    ),
                    task_id=task.id,
                    payload={
                        "options": options,
                        "baseline_id": baseline_id,
                        "task": task,
                        "counts": self._empty_counts(),
                        "empty_message": "定时任务正在搜索，请稍候...",
                    },
                )
            )
            run.title = f"定时 #{display_query(task.query)}"
            self._run_page(run)
        else:
            self._reset_run_tab(run, options, baseline_id, task)
        run.plan["active"] = True
        self._task_run_keys[task.id] = run.key
        # 定时任务的结果页放在后台，不打断用户当前正在看的页面。
        self._execute_search_run(run)
        self._update_task_buttons()

    def _reset_run_tab(
        self,
        run: TaskRun,
        options: SearchOptions,
        baseline_id: int | None,
        task,
    ) -> None:
        """在已有标签页里准备下一次运行：清空旧结果，保留同一个标签页。"""

        run.active = True
        run.canceled = False
        run.closing = False
        run.summary = None
        run.payload["options"] = options
        run.payload["baseline_id"] = baseline_id
        run.payload["task"] = task
        run.payload["counts"] = self._empty_counts()
        run.payload["empty_message"] = "定时任务正在搜索，请稍候..."
        run.payload.pop("failed", None)
        run.payload.pop("canceled", None)
        run.payload["viewing_id"] = None
        run.detail = (
            f"定时任务 #{task.id}\n关键字：{display_query(task.query)}\n"
            f"目录：{options.root}\n间隔：每 {task.interval_minutes} 分钟\n"
            "关闭标签页会停止这次定时任务"
        )
        if run.model is not None:
            run.model.clear()
            run.model.set_search_root(options.root)
            run.model.set_hierarchy(self.hierarchy_checkbox.isChecked())
        if run.table is not None:
            run.table.setSortingEnabled(False)
        if run.page is not None:
            title = (
                run.page.property("run_title_label")
                if run.page is not None
                else None
            )
            if isinstance(title, QLabel):
                title.setText(f"定时 {_shorten(display_query(options.term), 26)}")
            badge = run.page.property("run_badge")
            if isinstance(badge, QLabel):
                badge.setText("共 0 条")
            label = run.page.property("comparison_label")
            if isinstance(label, QLabel):
                label.setText("正在准备搜索…")
        self._set_run_page_status(run, "running")
        self.results_tabs.set_title(run.key, run.title, run.detail)
        self._sync_run_flags()
        self._update_run_badges()
        if self._current_search_run() is run:
            self._live_counts = self._empty_counts()
            self._viewing_record_id = None
            self._empty_message = run.payload["empty_message"]
            self._update_counts()
            self._update_result_count()
            self._update_placeholder()

    def _on_task_finished(
        self, summary: SearchSummary, run: TaskRun | None = None
    ) -> None:
        self._last_schedule_summary = summary
        task_id = run.task_id if run is not None else None
        task = self._scheduled_tasks.get(task_id) if task_id is not None else None
        if task is None and task_id is not None:
            try:
                task = self.database.get_scheduled_task(task_id)
            except Exception:
                task = None
            if task is not None:
                self._scheduled_tasks[task.id] = task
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
                    task_type=getattr(task, "task_type", "search") or "search",
                    snapshot_id=summary.record_id,
                    options_snapshot=getattr(task, "options_snapshot", "") or "",
                )
            except Exception:
                pass

        if summary.canceled:
            self.schedule_status_label.setText(f"{stamp} 任务已取消。")
        elif changes:
            text = (
                f"{stamp} 任务「{display_query(summary.options.term)}」"
                f"发现 {changes} 处变化："
                f"新增 {summary.counts.get('new', 0)}，"
                f"删除 {summary.counts.get('deleted', 0)}，"
                f"修改 {summary.counts.get('modified', 0)}。"
                f"共 {summary.counts.get('total', 0)} 条结果。"
            )
            if self._is_quiet_now():
                self.schedule_status_label.setText(
                    text + "当前处于免打扰时段，未弹出提醒。"
                )
                self.notice_bar.setVisible(False)
                self._update_quiet_state_label()
            else:
                self.schedule_status_label.setText(text)
                self.notice_label.setText(text)
                self.notice_bar.setVisible(True)
            self._notify_changes(summary, changes)
        else:
            self.schedule_status_label.setText(
                f"{stamp} 任务「{display_query(summary.options.term)}」未发现变化"
                f"（共 {summary.counts.get('total', 0)} 条结果）。"
            )
        self._refresh_history(select_id=summary.record_id, expand_selected=False)
        self._refresh_scheduled_tasks(select_id=task_id)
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
                task_type=getattr(task, "task_type", "search") or "search",
                snapshot_id=None,
                options_snapshot=getattr(task, "options_snapshot", "") or "",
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

    def _on_task_failed(
        self, message: str, run: TaskRun | None = None
    ) -> None:
        task_id = run.task_id if run is not None else None
        task = self._scheduled_tasks.get(task_id) if task_id is not None else None
        if task is not None:
            self._mark_task_failure(task, message)
        else:
            self.schedule_status_label.setText(f"定时任务失败：{message}")

    def _on_task_thread_finished(self) -> None:
        self._update_task_buttons()
        QTimer.singleShot(1500, self._check_due_tasks)

    def _notify_changes(self, summary: SearchSummary, changes: int) -> None:
        if self._is_quiet_now():
            return
        # 任务完成后的结果不再弹出系统通知、也不再闪烁任务栏。变化记录已由
        # 调用方照常保存，用户可在历史记录里手动查看；这里只保留一行状态栏
        # 提示，让界面仍能反映任务刚结束。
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
                normalize_query(record.query, record.match_mode)
                if record.case_sensitive
                else normalize_query(record.query, record.match_mode).casefold(),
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

    def _selected_history_group_key(self) -> str:
        item = self.history_tree.currentItem()
        return str(item.data(0, Qt.ItemDataRole.UserRole) or "") if item else ""

    def _refresh_history(
        self, select_id: int | None = None, *, expand_selected: bool = False
    ) -> None:
        # expand_selected 为旧调用保留：分组的展开状态记在 _expanded_groups 里。
        del expand_selected
        previous_id = select_id if select_id is not None else self._selected_history_id()
        previous_key = self._selected_history_group_key()
        wanted_key = previous_key or self._last_history_group_key
        source = self._history_source_filter
        try:
            records = self.database.list_searches(
                limit=self._history_limit,
                source=None if source == "all" else source,
            )
            total = self.database.count_searches(
                source=None if source == "all" else source
            )
        except Exception as exc:
            self._notify_status(f"读取历史记录失败：{exc}")
            return

        self._history_records = {record.id: record for record in records}
        self._history_total = total
        self._history_groups = self._filter_history_groups(self._build_groups(records))
        self._history_built_with_filter = source
        schedule_count = sum(
            1 for record in records if record.is_schedule
        )
        visible_records = sum(group.count for group in self._history_groups)
        self.history_count_badge.setText(
            f"{len(self._history_groups)} 组 / {visible_records:,} 条"
            + (
                f"（全部 {total:,}）"
                if self._history_keyword and visible_records != total
                else ""
            )
            + (f" · 定时 {schedule_count:,}" if source == "all" and schedule_count else "")
            if total
            else "0 组"
        )
        self.load_more_history_button.setVisible(total > len(records))
        self._update_records_badge()

        for group in self._history_groups:
            if previous_id is not None and any(
                record.id == previous_id for record in group.records
            ):
                wanted_key = group.key

        tree = self.history_tree
        tree.blockSignals(True)
        try:
            tree.clear()
            target_item: QTreeWidgetItem | None = None
            first_item: QTreeWidgetItem | None = None
            for group in self._history_groups:
                # 分组下挂每次运行；展开状态按分组 key 恢复。
                item = self._make_group_item(group)
                tree.addTopLevelItem(item)
                item.setExpanded(group.key in self._expanded_groups)
                if first_item is None:
                    first_item = item
                if group.key == wanted_key:
                    target_item = item
            chosen = target_item or first_item
            if chosen is not None:
                tree.setCurrentItem(chosen)
                # 左侧分组自动选中，同步刷新右侧运行记录（信号被屏蔽，手动补一次）。
                if hasattr(self, "history_runs_table"):
                    self._refresh_history_runs()
        finally:
            tree.blockSignals(False)

        self._update_history_empty_state()
        # 空仓提示文字已从界面上移除：这里只保留一块空白占位，不再写说明文字。
        self.history_empty_label.setText("")
        self._refresh_history_runs()
        self._update_history_actions()

    def _filter_history_groups(
        self, groups: list[HistoryGroup]
    ) -> list[HistoryGroup]:
        """按“筛选”按钮里的关键字过滤分组（空关键字返回全部）。"""

        keyword = (getattr(self, "_history_keyword", "") or "").strip().casefold()
        if not keyword:
            return groups
        kept: list[HistoryGroup] = []
        for group in groups:
            haystack = f"{group.query}\n{group.root}".casefold()
            if keyword in haystack:
                kept.append(group)
        return kept

    def _update_history_empty_state(self) -> None:
        """没有记录时也保留左右两栏（空的树 + 空表头），不留整块白板。"""

        has_records = self._history_total > 0
        self.has_history = has_records
        self.history_splitter.setVisible(True)
        self.history_empty_label.setVisible(False)

    def _make_group_item(self, group: HistoryGroup) -> QTreeWidgetItem:
        latest = group.latest
        label = (
            "文件夹"
            if group.folders_only
            else ("文件夹 + 文件" if group.include_folders else "文件")
        )
        schedule_note = (
            f" · 定时 {group.scheduled_count}" if group.scheduled_count else ""
        )
        item = QTreeWidgetItem(
            [
                f"{display_query(group.query)}  ({group.total_runs} 次"
                f"{schedule_note})"
            ]
        )
        item.setData(0, Qt.ItemDataRole.UserRole, group.key)
        item.setToolTip(
            0,
            f"关键字：{display_query(group.query)}\n"
            f"搜索目录：{group.root}\n"
            f"搜索范围：{label}\n"
            f"运行次数：{group.total_runs}"
            + (
                f"（其中定时任务 {group.scheduled_count} 次）"
                if group.scheduled_count
                else ""
            )
            + "\n"
            f"最近一次：{display_datetime(latest.started_at)}",
        )
        for record in group.records:
            item.addChild(self._make_run_item(group, record))
        return item

    def _make_run_item(
        self, group: HistoryGroup, record: SearchRecordSummary
    ) -> QTreeWidgetItem:
        """分组下面的一行：一次搜索运行（双击可加载当时的快照）。"""

        child = QTreeWidgetItem(
            [f"{display_datetime(record.started_at)}  ·  {record.result_count:,} 条"]
        )
        # UserRole 存分组 key，UserRole + 1 存记录 id，双击 / 右键按需取用。
        child.setData(0, Qt.ItemDataRole.UserRole, group.key)
        child.setData(0, Qt.ItemDataRole.UserRole + 1, int(record.id))
        child.setToolTip(
            0,
            f"开始时间：{display_datetime(record.started_at)}\n"
            f"结果：{record.result_count:,} 条\n"
            f"变化：新增 {record.new_count}，删除 {record.deleted_count}，"
            f"修改 {record.modified_count}\n"
            f"来源：{record.source_label}"
            + (
                f"（任务：#{record.task_id} {record.task_name}）"
                if record.task_id is not None
                else ""
            ),
        )
        return child

    def _refresh_history_runs(self) -> None:
        """右侧面板：只显示当前选中分组下的运行记录。"""

        group = self._selected_group()
        table = self.history_runs_table
        table.blockSignals(True)
        try:
            table.setRowCount(0)
            if group is None:
                # 没有选中分组时也直接显示空表格（列头仍在），不留整块白板；
                # 原来的“单击左侧分组…”说明文字已从界面移除。
                if hasattr(self, "history_runs_stack"):
                    self.history_runs_stack.setCurrentWidget(table)
                return
            self._last_history_group_key = group.key
            if hasattr(self, "history_runs_stack"):
                self.history_runs_stack.setCurrentWidget(table)
            self.history_runs_title.setText(
                f"{display_query(group.query)}  ·  {group.root}  ·  {group.count} 条运行"
            )
            for record in group.records:
                row = table.rowCount()
                table.insertRow(row)
                changed = (
                    f"新增 {record.new_count} 删除 {record.deleted_count} "
                    f"修改 {record.modified_count}"
                )
                cells = (
                    display_datetime(record.started_at),
                    f"{record.result_count:,}",
                    changed,
                    MATCH_MODES.get(record.match_mode, record.match_mode),
                    ("定时 · " if record.is_schedule else "手动 · ")
                    + ("已取消" if record.canceled else "已保存")
                    + (
                        f" · #{record.task_id}"
                        if record.task_id is not None
                        else ""
                    ),
                )
                for column, text in enumerate(cells):
                    cell = QTableWidgetItem(text)
                    if column == 0:
                        cell.setData(Qt.ItemDataRole.UserRole, int(record.id))
                    if record.is_schedule:
                        cell.setToolTip(
                            f"来源：{record.source_label}"
                            + (
                                f"\n任务：#{record.task_id} {record.task_name}"
                                if record.task_id is not None
                                else ""
                            )
                        )
                    table.setItem(row, column, cell)
        finally:
            table.blockSignals(False)
        self._update_history_actions()

    def _selected_history_id(self) -> int | None:
        """当前要操作的运行记录 id。

        优先取左栏选中的“运行”子项，其次取右侧运行记录表格中选中的行；
        只选中分组（没有选具体某次运行）时返回 None，由调用方按
        :meth:`_selected_group` 处理整组。
        """

        item = self.history_tree.currentItem()
        if item is not None and item.parent() is not None:
            try:
                return int(item.data(0, Qt.ItemDataRole.UserRole + 1))
            except (TypeError, ValueError):
                pass
        group = self._selected_group()
        if group is not None and group.records:
            # 只选中分组时按该组最近一次运行处理。
            return int(group.latest.id)
        table = self.history_runs_table
        row = table.currentRow()
        if row >= 0:
            cell = table.item(row, 0)
            if cell is not None:
                try:
                    return int(cell.data(Qt.ItemDataRole.UserRole))
                except (TypeError, ValueError):
                    pass
        return None

    def _group_for_key(self, key: str) -> HistoryGroup | None:
        if not key:
            return None
        for group in self._history_groups:
            if group.key == key:
                return group
        return None

    def _selected_group(self) -> HistoryGroup | None:
        return self._group_for_key(self._selected_history_group_key())

    def _on_history_group_selected(self) -> None:
        self._refresh_history_runs()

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

    def _on_history_run_double_clicked(self, index) -> None:
        cell = self.history_runs_table.item(index.row(), 0)
        if cell is None:
            return
        try:
            record_id = int(cell.data(Qt.ItemDataRole.UserRole))
        except (TypeError, ValueError):
            return
        self._load_history_record(record_id)

    def _on_history_tree_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        """双击运行子项加载它；双击分组加载该组最近一次运行的快照。"""

        self._on_history_double_clicked(item)

    def _on_history_double_clicked(self, item: QTreeWidgetItem) -> None:
        parent = item.parent()
        if parent is not None:
            try:
                record_id = int(item.data(0, Qt.ItemDataRole.UserRole + 1))
            except (TypeError, ValueError):
                record_id = 0
            if record_id > 0:
                self._load_history_record(record_id)
                return
        group = self._group_for_key(
            str(item.data(0, Qt.ItemDataRole.UserRole) or "")
        )
        if group is None or not group.records:
            return
        self._load_history_record(group.latest.id)

    def _load_selected_history(self) -> None:
        record_id = self._selected_history_id()
        if record_id is None:
            return
        self._load_history_record(record_id)

    def _load_history_record(self, record_id: int) -> None:
        try:
            data = self.database.get_search(record_id)
        except Exception as exc:
            # 打开记录失败只在状态栏提示，不弹窗打断浏览。
            self._notify_status(f"读取历史记录失败：{exc}")
            return
        if data is None:
            self._notify_status("这条搜索记录可能已经被删除，正在刷新记录列表。")
            self._refresh_history()
            return

        record, rows = data
        self._populate_form(record)
        # 历史快照单独开一个标签页：正在运行的搜索结果不会被覆盖。
        for run in self._runs_of("search"):
            if run.payload.get("viewing_id") == record.id:
                run.model.set_rows(rows)
                self._activate_run(run)
                self._select_history_item(record.id)
                return
        run = self._register_run(
            TaskRun(
                key=self._new_run_key("search", automated=record.is_schedule),
                kind="search",
                automated=record.is_schedule,
                title=f"记录 #{record.id} {display_query(record.query)}",
                created_at=time.time(),
                detail="这条是历史记录；再次查看不会打开重复的标签页。",
                task_id=record.task_id,
            )
        )
        run.title = f"记录 {_shorten(display_query(record.query), 22)}"
        run.payload.update(
            {
                "options": SearchOptions(
                    root=record.root,
                    term=record.query,
                    match_mode=record.match_mode,
                    case_sensitive=record.case_sensitive,
                    include_hidden=record.include_hidden,
                    include_folders=record.include_folders,
                    folders_only=record.folders_only,
                ),
                "viewing_id": record.id,
                "empty_message": "该历史记录没有结果",
                "counts": {
                    "first": record.first_count,
                    "new": record.new_count,
                    "deleted": record.deleted_count,
                    "modified": record.modified_count,
                    "unchanged": record.unchanged_count,
                    "total": record.result_count,
                },
            }
        )
        self._run_page(run)
        run.model.clear()
        run.model.set_search_root(record.root)
        run.model.set_rows(rows)
        load_with_run_filter = self._filter_timer.isActive()
        self._filter_timer.stop()
        self.result_filter_bar.apply_to(run.model)
        if load_with_run_filter:
            self._filter_timer.start()
        run.table.setSortingEnabled(True)
        run.table.sortByColumn(
            3 if self.hierarchy_checkbox.isChecked() else 0,
            Qt.SortOrder.AscendingOrder,
        )
        label = f"记录 {_shorten(display_query(record.query), 22)}"
        state = "已取消" if record.canceled else "快照"
        self.results_tabs.set_title(
            run.key,
            f"{label} · {record.result_count:,} 条 · {state}",
            run.detail,
        )
        badge = run.page.property("run_badge") if run.page is not None else None
        if isinstance(badge, QLabel):
            badge.setText(f"共 {record.result_count:,} 条")
        hint_label = run.page.property("run_hint") if run.page is not None else None
        if isinstance(hint_label, QLabel):
            hint_label.setText("历史快照")
        self._bind_current_search_run(run)
        self.progress_bar.setVisible(False)
        self._show_tab("results")

        state_text = "已取消的部分记录" if record.canceled else "历史记录快照"
        self.status_label.setText(
            f"正在查看{state_text}：开始于 {display_datetime(record.started_at)}，"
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
        label_widget = run.page.property("comparison_label") if run.page is not None else None
        if isinstance(label_widget, QLabel):
            label_widget.setText(comparison)
        self.comparison_label.setText(comparison)
        self._select_history_item(record.id)
        self._update_history_actions()

    def _populate_form(self, record: SearchRecordSummary) -> None:
        self.root_edit.setText(record.root)
        self.query_edit.setText(display_query(record.query))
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
                f"关键字：{_shorten(display_query(group.query), 60)}\n"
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
                f"关键字：{_shorten(display_query(record.query), 60)}\n"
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
        self._refresh_history()
        self.status_label.setText(f"已清空 {removed:,} 条搜索记录。")

    def _clear_result_view(self, message: str) -> None:
        self.results_model.clear()
        self._live_counts = self._empty_counts()
        self._update_counts()
        self._update_result_count()
        self._viewing_record_id = None
        self._empty_message = ""
        self._update_placeholder()
        self.comparison_label.setText("尚未进行搜索。完成搜索后，这里会显示对比信息。")
        self.status_label.setText(message)

    # --------------------------------------------------------------- filters ---
    def _schedule_result_filter(self) -> None:
        self._filter_timer.start()

    def _reset_filters(self) -> None:
        self._filter_timer.stop()
        bar = getattr(self, "result_filter_bar", None)
        if bar is not None:
            bar.clear()
            return
        self.results_model.set_filters("all", "", "")

    def _apply_result_filters(self) -> None:
        bar = getattr(self, "result_filter_bar", None)
        if bar is not None:
            # 筛选对每个任务标签页各自生效：当前页刷新显示，其它页在切换时套用。
            run = self._current_search_run()
            if run is not None and run.model is not None:
                self.results_model = run.model
            bar.apply_to(self.results_model)
            if hasattr(self, "result_filter_button"):
                self.result_filter_button.set_active(bar.is_active())
        else:
            status = self.status_filter_combo.currentData() or "all"
            self.results_model.set_filters(
                status,
                self.result_filter_edit.text(),
                self.folder_filter_edit.text(),
            )
        self._update_result_count()
        self._update_placeholder()

    def _apply_copy_result_filter(self) -> None:
        """复制结果筛选：对每个复制任务标签页各自生效。"""

        bar = getattr(self, "copy_result_filter_bar", None)
        if bar is None:
            return
        if hasattr(self, "copy_result_filter_button"):
            self.copy_result_filter_button.set_active(bar.is_active())
        values = bar.values()
        text = (values["text"] or "").strip().casefold()
        suffixes = tuple(item.lstrip(".") for item in values["suffixes"])
        size_mode = values["size_mode"]
        size_min = values["size_min"]
        size_max = values["size_max"]
        mtime_from = values["mtime_from"]
        mtime_to = values["mtime_to"]
        for run in self._runs_of("copy"):
            page = run.page
            table = page.property("log_table") if page is not None else None
            if table is None:
                continue
            rows = page.property("rows")
            rows = rows if isinstance(rows, list) else []
            visible = 0
            table.blockSignals(True)
            try:
                for row in range(table.rowCount()):
                    meta = rows[row] if row < len(rows) else {}
                    path = str(meta.get("path", ""))
                    name = str(meta.get("name", ""))
                    size = int(meta.get("size", 0))
                    mtime = float(meta.get("mtime", 0.0))
                    show = True
                    if text and text not in f"{name}\n{path}".casefold():
                        show = False
                    elif suffixes and (
                        os.path.splitext(name or path)[1].lstrip(".").casefold()
                        not in suffixes
                    ):
                        show = False
                    elif size_mode != "any":
                        if size_mode == "gt" and size <= size_min:
                            show = False
                        elif size_mode == "lt" and size >= size_min:
                            show = False
                        elif size_mode == "between" and not (
                            size_min <= size <= size_max
                        ):
                            show = False
                    if show and mtime_from and mtime and mtime < mtime_from:
                        show = False
                    if show and mtime_to and mtime and mtime > mtime_to:
                        show = False
                    table.setRowHidden(row, not show)
                    if show:
                        visible += 1
            finally:
                table.blockSignals(False)
        if hasattr(self, "copy_log_hint") and not bar.is_active():
            self.copy_log_hint.setText(
                "复制开始后，每个任务标签页里会显示每个文件的处理结果。"
            )

    def _on_hierarchy_toggled(self, checked: bool) -> None:
        # 层级显示对每个任务标签页都生效。
        for run in self._runs_of("search"):
            if run.model is not None:
                run.model.set_hierarchy(checked)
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
        badge = (
            f"显示 {visible:,} / {total:,} 条"
            if total > 0 and visible != total
            else f"共 {total:,} 条"
        )
        if hasattr(self, "result_count_badge"):
            # 兼容旧引用；结果页的标题行已移除，条数显示在任务标签页标题上。
            self.result_count_badge.setText(badge)
        run = self._current_search_run()
        page_badge = (
            run.page.property("run_badge") if run is not None and run.page else None
        )
        if isinstance(page_badge, QLabel):
            page_badge.setText(badge)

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
        # 只在“全部收藏”时显示“收藏夹”列：点开某个分类后，列表里的文件
        # 都属于这个分类，再写一遍分类名是多余的。
        table.setColumnHidden(1, folder is not None)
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
        except Exception as exc:
            self._show_error("收藏失败", str(exc))
            return

        # 收藏本质是复制：放进“复制结果”里跑一个任务，进度、当前文件、
        # 每个文件的结果都能看到，而且大文件不会卡住界面。
        self._start_favorite_run(folder, paths)

    def _start_favorite_run(
        self, folder: FavoriteFolderRecord, paths: list[str]
    ) -> None:
        """在“复制结果”里为收藏文件开一个带进度的任务。"""

        if self.favorites is None:
            return
        destination = str(self.favorites.folder_dir(folder))
        source_root = str(Path(paths[0]).parent) if paths else destination
        try:
            options = CopyOptions(
                source=source_root, destination=destination, mode="mirror"
            )
        except Exception:
            options = CopyOptions(source=destination, destination=destination)
        run = TaskRun(
            key=self._new_run_key("copy", False),
            kind="copy",
            automated=False,
            title=f"收藏 {len(paths)} 个文件 → {folder.name}",
            created_at=time.time(),
            detail=(
                f"收藏到：{destination}\n"
                f"共 {len(paths)} 个文件；原文件不会被移动。"
            ),
            payload={
                "options": options,
                "favorite": True,
                "folder_id": folder.id,
            },
        )
        page = self._run_page(run)
        self._register_run(run)
        pause_button = page.property("pause_button") if page is not None else None
        if pause_button is not None:
            # 收藏任务不支持暂停，别让按钮看起来可以点。
            pause_button.setEnabled(False)
            pause_button.hide()
        # 直接跳到“复制结果”，让用户看到进度。
        self._switch_subpage("copy_results")
        self.copy_results_tabs.show_page(run.key)

        worker = FavoriteCopyWorker(self.favorites, folder, paths, self)
        run.worker = worker
        worker.progress_ready.connect(self._on_copy_progress)
        worker.file_ready.connect(self._on_copy_file_result)
        worker.favorite_finished.connect(self._on_favorite_copy_finished)
        worker.finished.connect(self._on_copy_thread_finished)
        self._sync_run_flags()
        self._update_run_badges()
        worker.start()

    def _on_favorite_copy_finished(self, payload: dict) -> None:
        """收藏（复制）结束：更新标签页状态与收藏夹列表。"""

        worker = self.sender()
        run = self._running_for(worker)
        folder = getattr(worker, "folder", None)
        folder_id = getattr(folder, "id", None)
        if run is None:
            # 标签页已被关掉：文件已经复制/入库的部分仍要刷新列表。
            if folder_id is not None:
                self._refresh_favorites_folders(select_id=folder_id)
            return
        added = len(payload.get("added") or [])
        skipped = len(payload.get("skipped") or [])
        errors = payload.get("errors") or []
        canceled = bool(payload.get("canceled"))
        run.payload["failed"] = bool(payload.get("error")) and not added
        self._mark_run_done(run)
        if run.page is not None:
            bar = run.page.property("progress_bar")
            if bar is not None:
                bar.setRange(0, 100)
                bar.setValue(100)
            self._set_copy_page_label(run.page, "phase_label", "收藏完成")
            self._set_run_page_status(run, run.state)
        self.copy_results_tabs.set_title(
            run.key, f"{_shorten(run.title, 22)} · 已结束", run.detail
        )
        if folder_id is not None:
            self._refresh_favorites_folders(select_id=folder_id)
        parts = [f"已收藏 {added} 个文件到「{getattr(folder, 'name', '收藏夹')}」"]
        if skipped:
            parts.append(f"跳过 {skipped} 个已收藏文件")
        if errors:
            parts.append(f"{len(errors)} 个失败")
        if canceled:
            parts.append("已停止")
        self.status_label.setText("；".join(parts) + "。")
        if errors:
            self._show_warning("部分文件未能收藏", "\n".join(str(e) for e in errors[:12]))
        if run.closing:
            self._remove_run(run.key)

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
        # 关键词在“搜索参数”子页里，先切回参数子页再定位。
        self._show_tab("search")
        self._select_segment(self.search_segments, 0)
        self.query_edit.setFocus()
        self.query_edit.selectAll()

    def _focus_root(self) -> None:
        self._show_tab("search")
        self._select_segment(self.search_segments, 0)
        self.root_edit.setFocus()
        self.root_edit.selectAll()

    def _handle_escape(self) -> None:
        if self.result_filter_button.popup.isVisible():
            self.result_filter_button.close_popup()
            return
        run = self._current_search_run()
        if run is not None and run.active:
            # Esc 只停止当前标签页的任务（不再弹确认框），其它任务继续运行。
            self._close_run(run.key, confirm=False)
        else:
            self.result_filter_edit.clear()
            self.folder_filter_edit.clear()

    def _tab_index(self, key: str) -> int:
        """按稳定 tabData key 找标签位置（拖动后位置会变，key 不变）。"""

        clean = str(key or "").strip()
        # 旧版子页 key（copy_runs / history / quiet …）现在没有对应标签，
        # 先映射到它所属的顶层标签，再按 tabData 查找位置。
        clean = self._legacy_tab_keys.get(clean, clean)
        if not clean:
            return -1
        tab_bar = self.tabs.tabBar()
        for index in range(self.tabs.count()):
            if str(tab_bar.tabData(index) or "") == clean:
                return index
        return -1

    def _normalize_tab_key(self, key: str) -> str:
        clean = str(key or "").strip()
        return self._legacy_tab_keys.get(clean, clean)

    def _show_tab(self, key: str) -> None:
        clean = str(key or "").strip()
        # 旧版子页 key 必须优先处理：settings / quiet 这类 key 会被
        # _tab_index 映射成顶层标签，直接走标签分支就丢掉子页切换了。
        if clean in self._legacy_subpage_keys:
            self._switch_subpage(clean)
            return
        index = self._tab_index(clean)
        if index >= 0:
            self.tabs.setCurrentIndex(index)

    def _switch_subpage(self, key: str) -> bool:
        """把旧版“子页”key（copy_runs / history / results …）切到对应分段按钮。

        返回 True 表示确实切换了某个子页。
        """

        legacy = str(key or "").strip()
        if legacy in {"copy_runs", "copy_results"}:
            # 复制记录已统一到“记录”页；复制结果仍是复制页的子页。
            if legacy == "copy_runs":
                self._show_tab("records")
                return self._select_segment(self.records_segments, 1)
            self._show_tab("copy")
            return self._select_segment(self.copy_segments, 1)
        if legacy == "results":
            self._show_tab("search")
            return self._select_segment(self.search_segments, 1)
        if legacy in {"settings", "params"}:
            self._show_tab("search")
            return self._select_segment(self.search_segments, 0)
        if legacy in {"history", "schedule_runs"}:
            segment = 2 if legacy == "schedule_runs" else 0
            self._show_tab("records")
            return self._select_segment(self.records_segments, segment)
        if legacy == "quiet":
            self._show_tab("schedule")
            self.settings.setValue("window/quiet_collapsed", False)
            self._apply_quiet_collapsed(False)
            return True
        return False

    @staticmethod
    def _select_segment(segments: SegmentedButtons, index: int) -> bool:
        """切换分段按钮；Qt 不会为已选中的按钮发 clicked，所以这里显式派发。"""

        if not (0 <= index < segments.count()):
            return False
        for position, button in enumerate(segments._buttons):
            button.blockSignals(True)
            button.setChecked(position == index)
            button.blockSignals(False)
        segments.currentChanged.emit(index)
        return True

    def _show_tab_at(self, position: int) -> None:
        """Ctrl+1~9：按当前显示位置切换标签，position 从 1 开始。"""

        index = position - 1
        if 0 <= index < self.tabs.count():
            self.tabs.setCurrentIndex(index)

    def _tab_order_keys(self) -> list[str]:
        tab_bar = self.tabs.tabBar()
        return [
            str(tab_bar.tabData(index)) for index in range(self.tabs.count())
        ]

    def _save_tab_order(self) -> None:
        self.settings.setValue("window/tab_order", self._tab_order_keys())

    def _on_tab_moved(self, _from_index: int, _to_index: int) -> None:
        # 拖动完成后同时保存 tabData 顺序和当前页 key，下次恢复时按 key 校验。
        self._save_tab_order()
        tab_bar = self.tabs.tabBar()
        self.settings.setValue(
            "window/tab_key", str(tab_bar.tabData(self.tabs.currentIndex()) or "")
        )
        self.settings.sync()

    def _restore_tab_order(self) -> None:
        """按保存的 key 顺序重排标签。

        只屏蔽 ``currentChanged``（用 ``self.tabs.blockSignals``）；``tabBar``
        的信号必须保持连通，QTabWidget 依赖 ``tabMoved`` 同步移动页面，
        屏蔽 tabBar 会让标签文字与页面内容错位。
        """

        saved = self.settings.value("window/tab_order")
        if isinstance(saved, str):
            saved = [saved]
        tab_bar = self.tabs.tabBar()
        saved_key = self._normalize_tab_key(
            str(self.settings.value("window/tab_key", "", type=str) or "")
        )
        current_key = saved_key or str(
            tab_bar.tabData(self.tabs.currentIndex()) or ""
        )
        keys: list[str] = []
        if isinstance(saved, list):
            for item in saved:
                key = self._normalize_tab_key(str(item))
                if (
                    key
                    and key not in keys
                    and self._tab_index(key) >= 0
                ):
                    keys.append(key)
        if not keys:
            return
        # 没出现在保存顺序里的新标签按默认顺序追加在末尾。
        for key in self._tab_order_keys():
            if key not in keys:
                keys.append(key)
        self.tabs.blockSignals(True)
        try:
            for target, key in enumerate(keys):
                current_index = self._tab_index(key)
                if current_index < 0 or current_index == target:
                    continue
                if target >= self.tabs.count():
                    break
                tab_bar.moveTab(current_index, target)
        finally:
            self.tabs.blockSignals(False)
        # 恢复顺序后按 key 重新定位当前页，保证选中项与页面一致。
        self._restore_selected_tab(current_key)

    def _restore_selected_tab(self, current_key: str) -> None:
        """恢复顺序后按 key 重新定位当前页（key 优先于位置）。"""

        tab_bar = self.tabs.tabBar()
        if not current_key:
            current_key = self._normalize_tab_key(
                str(self.settings.value("window/tab_key", "", type=str) or "")
            )
        index = self._tab_index(current_key) if current_key else -1
        if index < 0:
            legacy_index = -1
            for legacy in self._legacy_tab_order:
                legacy_index = self._tab_index(legacy)
                if legacy_index >= 0:
                    break
            index = legacy_index
        if index < 0:
            index = 0
        if self.tabs.count():
            self.tabs.setCurrentIndex(index)
            self.settings.setValue(
                "window/tab_key", str(tab_bar.tabData(index) or "")
            )
            legacy_key = self._normalize_tab_key(current_key)
            if legacy_key and self._tab_index(legacy_key) < 0:
                self._switch_subpage(legacy_key)

    def _tab_tooltip(self, key: str) -> str:
        return {
            "search": "搜索参数与搜索结果",
            "copy": "复制参数与复制结果",
            "records": "搜索记录、复制记录与定时任务记录",
            "schedule": "搜索任务、复制任务与免打扰时段",
            "favorites": "收藏夹分类与收藏文件",
        }.get(key, "")

    def _on_tab_changed(self, index: int) -> None:
        key = str(self.tabs.tabBar().tabData(index) or "")
        if key == "search":
            self._update_result_count()
        elif key == "copy":
            self._update_copy_run_actions()
        elif key == "records":
            self._refresh_record_category()
        elif key == "favorites":
            self._refresh_favorites_folders()
        elif key == "schedule":
            self._refresh_scheduled_tasks()
            self._refresh_copy_tasks()
            self._refresh_quiet_periods()
        if key:
            self.settings.setValue("window/tab_key", key)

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

    def _open_path(
        self, path: str, error_title: str, *, silent: bool = False
    ) -> None:
        """在资源管理器里打开路径。

        ``silent=True`` 用于“打开记录”这类操作：目标文件夹被移动或删除时只在
        状态栏说明，不弹模态框打断操作。
        """

        if not path or not os.path.exists(path):
            if silent:
                self._notify_status(f"{error_title}：路径不存在 {path}")
            else:
                self._show_warning(error_title, f"路径不存在：\n{path}")
            return
        try:
            if hasattr(os, "startfile"):
                os.startfile(path)  # type: ignore[attr-defined]
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        except Exception as exc:
            if silent:
                self._notify_status(f"{error_title}：{exc}")
            else:
                self._show_warning(error_title, f"{exc}\n\n{path}")

    def _notify_status(self, text: str) -> None:
        """非致命的读取 / 打开失败只在状态栏说明，不弹模态框。"""

        label = getattr(self, "status_label", None)
        if label is None:
            return
        label.setText(text)
        label.setToolTip(text)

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
        if not getattr(self, "_did_apply_window_rect", False):
            self._did_apply_window_rect = True
            # 首次显示时窗口系统可能把窗口压到屏幕大小以内，resize 不一定
            # 能立刻生效；等这轮显示完成后（下一轮事件循环）再摆一次。
            QTimer.singleShot(0, self._apply_pending_window_rect)
            self._arm_geometry_saving()
        self._clamp_to_screen()
        if not self._did_initial_show_refresh:
            self._did_initial_show_refresh = True
            QTimer.singleShot(0, self._refresh_history)

    # ------------------------------------------------------- geometry state ---
    def changeEvent(self, event) -> None:
        # 最大化 / 还原 / 最小化切换时立刻记下普通窗口矩形，进程被强杀也不丢。
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self._schedule_geometry_save()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self._schedule_geometry_save()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._schedule_geometry_save()

    def _arm_geometry_saving(self) -> None:
        """窗口完成首次显示后才允许记录位置/大小。

        显示过程中的自动调整（最小尺寸、样式布局）不是用户改动，不能覆盖
        已保存的值；首次显示结束后才打开记录开关。
        """

        def arm() -> None:
            self._window_rect_saved = True

        QTimer.singleShot(0, arm)

    def _schedule_geometry_save(self) -> None:
        """位置/大小变化后防抖保存，拖动窗口时不会反复写 QSettings。"""

        if self._restoring_settings or not hasattr(self, "settings"):
            return
        if not self._window_rect_saved:
            # 还没恢复完成（首次显示前后的自动调整），不能当成用户改动保存。
            return
        timer = getattr(self, "_geometry_save_timer", None)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(600)
            timer.timeout.connect(self._flush_geometry_save)
            self._geometry_save_timer = timer
        timer.start()

    def _flush_geometry_save(self) -> None:
        if self._restoring_settings or not self._window_rect_saved:
            return
        try:
            self._save_window_geometry()
            self.settings.sync()
        except (RuntimeError, TypeError, ValueError):
            # 窗口正在销毁时 QSettings/saveGeometry 可能抛错，关闭流程会再存一次。
            pass

    # ---------------------------------------------------------------- close ---
    def closeEvent(self, event) -> None:
        self._save_settings()
        if not self._stop_all_workers():
            self._show_info(
                "正在停止任务",
                "仍有任务线程在清理或保存结果，请稍候再关闭窗口。",
            )
            event.ignore()
            return
        self._sync_run_flags()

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
        # 退出前清掉滚轮过滤器的控件登记：进程结束时 C++ 对象被批量销毁，
        # 留着这些 id 键会让事件过滤器在析构阶段摸到已释放的控件。
        MouseWheelScrollFilter.shutdown()
        super().closeEvent(event)
        if self.tray_icon is not None and not self._really_quit:
            self.tray_icon.hide()
            QApplication.quit()
