"""Result table model, status badge delegate and table view helpers."""

from __future__ import annotations

import os

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
)

from .core import (
    STATUS_LABELS,
    STATUS_SORT_ORDER,
    ResultRow,
    RowStatus,
    display_mtime,
    format_size,
)

STATUS_DESCRIPTIONS = {
    RowStatus.FIRST: "这是该搜索的首次记录，后续搜索会以它为对比基线。",
    RowStatus.NEW: "该文件不在以前的搜索结果中，是本次新增的文件。",
    RowStatus.DELETED: "该文件存在于以前的结果中，但本次搜索没有找到。",
    RowStatus.MODIFIED: "该文件与上次搜索结果相比，大小或修改时间发生了变化。",
    RowStatus.UNCHANGED: "该文件与上次搜索结果一致。",
}

BASE_ROW = QColor("#FFFFFF")
ALT_ROW = QColor("#FAFBFD")
HOVER_ROW = QColor("#F3F7FF")
TEXT_COLOR = QColor("#1F2937")
MUTED_COLOR = QColor("#64748B")
DELETED_TEXT = QColor("#94A3B8")


class ResultsTableModel(QAbstractTableModel):
    HEADERS = ("状态", "名称", "类型", "所在目录", "大小", "修改时间")

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._rows: list[ResultRow] = []
        self._visible: list[int] = []
        self._status_filter = "all"
        self._text_filter = ""
        self._folder_filter = ""
        self._kind_filter = "all"  # all / files / folders
        self._suffixes: tuple[str, ...] = ()
        self._size_mode = "any"  # any / gt / lt / between
        self._size_min = 0
        self._size_max = 0
        self._mtime_from = 0.0  # epoch 秒，0 表示不限
        self._mtime_to = 0.0
        self._hierarchy = False
        self._search_root = ""
        self._sort_column = -1
        self._sort_order = Qt.SortOrder.AscendingOrder

    # ---- basic Qt model API -------------------------------------------------
    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        if parent.isValid():
            return 0
        return len(self._visible)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        if parent.isValid():
            return 0
        return len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if (
            orientation == Qt.Orientation.Horizontal
            and role == Qt.ItemDataRole.DisplayRole
            and 0 <= section < len(self.HEADERS)
        ):
            return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._visible)):
            return None
        row = self._rows[self._visible[index.row()]]
        column = index.column()

        if role == Qt.ItemDataRole.DisplayRole:
            if column == 0:
                return STATUS_LABELS[row.status]
            if column == 1:
                return row.name
            if column == 2:
                return "文件夹" if row.is_dir else "文件"
            if column == 3:
                return self._directory_text(row)
            if column == 4:
                return "" if row.is_dir else format_size(row.size)
            if column == 5:
                return display_mtime(row.mtime)
            return None

        if role == Qt.ItemDataRole.UserRole and column == 0:
            return row.status.value

        if role == Qt.ItemDataRole.ToolTipRole:
            if column == 0:
                return STATUS_DESCRIPTIONS[row.status]
            if column == 4:
                return "" if row.is_dir else f"大小：{format_size(row.size)}"
            return row.path

        if role == Qt.ItemDataRole.TextAlignmentRole:
            if column == 4:
                return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            if column == 5:
                return Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            return Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter

        if role == Qt.ItemDataRole.ForegroundRole:
            if row.status == RowStatus.DELETED:
                return DELETED_TEXT
            if column == 3:
                return MUTED_COLOR
            return TEXT_COLOR

        return None

    def flags(self, index: QModelIndex):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return (
            Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
        )

    # ---- public helpers -----------------------------------------------------
    @property
    def total_rows(self) -> int:
        return len(self._rows)

    @property
    def visible_rows(self) -> int:
        return len(self._visible)

    def row_at(self, view_row: int) -> ResultRow | None:
        if 0 <= view_row < len(self._visible):
            return self._rows[self._visible[view_row]]
        return None

    def set_rows(self, rows: list[ResultRow]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self._sort_column = -1
        self._rebuild_visible()
        self.endResetModel()

    def append_rows(self, rows: list[ResultRow]) -> None:
        if not rows:
            return
        first_source_index = len(self._rows)
        new_visible: list[int] = []
        for offset, row in enumerate(rows):
            if self._accepts(row):
                new_visible.append(first_source_index + offset)

        start_visible = len(self._visible)
        if new_visible:
            self.beginInsertRows(
                QModelIndex(), start_visible, start_visible + len(new_visible) - 1
            )
        self._rows.extend(rows)
        self._visible.extend(new_visible)
        if new_visible:
            self.endInsertRows()

    def clear(self) -> None:
        self.set_rows([])

    def set_filters(
        self,
        status_filter: str,
        text_filter: str,
        folder_filter: str = "",
        *,
        kind_filter: str = "all",
        suffixes: tuple[str, ...] | list[str] = (),
        size_mode: str = "any",
        size_min: int = 0,
        size_max: int = 0,
        mtime_from: float = 0.0,
        mtime_to: float = 0.0,
    ) -> None:
        text_filter = text_filter.strip().casefold()
        folder_filter = folder_filter.strip().casefold()
        kind_filter = kind_filter if kind_filter in ("files", "folders") else "all"
        clean_suffixes = tuple(
            sorted(
                {
                    "." + str(item).strip().lstrip("*.").casefold()
                    for item in suffixes
                    if str(item).strip().lstrip("*.")
                }
            )
        )
        size_mode = size_mode if size_mode in ("gt", "lt", "between") else "any"
        size_min = max(0, int(size_min))
        size_max = max(0, int(size_max))
        if size_mode == "between" and size_max < size_min:
            size_min, size_max = size_max, size_min
        mtime_from = max(0.0, float(mtime_from or 0.0))
        mtime_to = max(0.0, float(mtime_to or 0.0))
        if (
            status_filter == self._status_filter
            and text_filter == self._text_filter
            and folder_filter == self._folder_filter
            and kind_filter == self._kind_filter
            and clean_suffixes == self._suffixes
            and size_mode == self._size_mode
            and size_min == self._size_min
            and size_max == self._size_max
            and mtime_from == self._mtime_from
            and mtime_to == self._mtime_to
        ):
            return
        self.beginResetModel()
        self._status_filter = status_filter
        self._text_filter = text_filter
        self._folder_filter = folder_filter
        self._kind_filter = kind_filter
        self._suffixes = clean_suffixes
        self._size_mode = size_mode
        self._size_min = size_min
        self._size_max = size_max
        self._mtime_from = mtime_from
        self._mtime_to = mtime_to
        self._rebuild_visible()
        self.endResetModel()

    def has_extra_filters(self) -> bool:
        return self._extra_filters_active(
            kind_filter=self._kind_filter,
            suffixes=self._suffixes,
            size_mode=self._size_mode,
            mtime_from=self._mtime_from,
            mtime_to=self._mtime_to,
        )

    @staticmethod
    def _extra_filters_active(
        *,
        kind_filter: str,
        suffixes: tuple[str, ...],
        size_mode: str,
        mtime_from: float,
        mtime_to: float,
    ) -> bool:
        return bool(
            kind_filter != "all"
            or suffixes
            or size_mode != "any"
            or mtime_from
            or mtime_to
        )

    def set_search_root(self, root: str) -> None:
        self._search_root = os.path.normpath(root) if root else ""

    def set_hierarchy(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._hierarchy:
            return
        self.beginResetModel()
        self._hierarchy = enabled
        self.endResetModel()

    def sort(self, column: int, order=Qt.SortOrder.AscendingOrder) -> None:
        if not (0 <= column < len(self.HEADERS)):
            return
        self.beginResetModel()
        self._sort_column = column
        self._sort_order = order
        self._rows.sort(key=lambda row: self._sort_key(row, column))
        if order == Qt.SortOrder.DescendingOrder:
            self._rows.reverse()
        self._rebuild_visible()
        self.endResetModel()

    # ---- internals ----------------------------------------------------------
    def _accepts(self, row: ResultRow) -> bool:
        if self._status_filter == "changed":
            if row.status not in (
                RowStatus.NEW,
                RowStatus.DELETED,
                RowStatus.MODIFIED,
            ):
                return False
        elif self._status_filter != "all":
            if row.status.value != self._status_filter:
                return False
        if self._folder_filter:
            if row.is_dir:
                folder_haystack = f"{row.name}\n{row.path}"
            else:
                folder_haystack = f"{row.directory}\n{row.path}"
            if self._folder_filter not in folder_haystack.casefold():
                return False
        if not self._extra_filters_active(
            kind_filter=self._kind_filter,
            suffixes=self._suffixes,
            size_mode=self._size_mode,
            mtime_from=self._mtime_from,
            mtime_to=self._mtime_to,
        ) and not self._text_filter:
            return True
        if self._kind_filter == "files" and row.is_dir:
            return False
        if self._kind_filter == "folders" and not row.is_dir:
            return False
        if self._suffixes:
            if row.is_dir:
                return False
            if os.path.splitext(row.name)[1].casefold() not in self._suffixes:
                return False
        if self._size_mode != "any":
            size = int(row.size)
            if self._size_mode == "gt" and size <= self._size_min:
                return False
            if self._size_mode == "lt" and size >= self._size_min:
                return False
            if self._size_mode == "between" and not (
                self._size_min <= size <= self._size_max
            ):
                return False
        if self._mtime_from:
            if float(row.mtime) < self._mtime_from:
                return False
        if self._mtime_to:
            if float(row.mtime) > self._mtime_to:
                return False
        if not self._text_filter:
            return True
        haystack = f"{row.name}\n{row.directory}\n{row.path}".casefold()
        return self._text_filter in haystack

    def _directory_text(self, row: ResultRow) -> str:
        if not self._hierarchy or not self._search_root:
            return row.directory
        # A folder result sits at its own depth; a file sits one level deeper
        # than the folder that contains it.  That keeps a matching folder and
        # the files inside it visually separated instead of overlapping at the
        # same indentation.
        try:
            if row.is_dir:
                relative = os.path.relpath(row.path, self._search_root)
                depth = relative.count(os.sep)
            else:
                relative = os.path.relpath(row.directory, self._search_root)
                depth = 0 if relative in (".", "") else relative.count(os.sep) + 1
        except (OSError, ValueError):
            return row.directory
        if relative in (".", ""):
            return os.path.basename(self._search_root) or self._search_root
        return f"{'    ' * depth}└ {relative}"

    def _rebuild_visible(self) -> None:
        self._visible = [index for index, row in enumerate(self._rows) if self._accepts(row)]

    @staticmethod
    def _sort_key(row: ResultRow, column: int):
        if column == 0:
            return (
                STATUS_SORT_ORDER.get(row.status, 99),
                row.name.casefold(),
                row.path.casefold(),
            )
        if column == 1:
            return (row.name.casefold(), row.path.casefold())
        if column == 2:
            return (row.is_dir, row.name.casefold(), row.path.casefold())
        if column == 3:
            return (row.directory.casefold(), row.name.casefold())
        if column == 4:
            return (row.size, row.name.casefold())
        if column == 5:
            return (row.mtime, row.name.casefold())
        return row.path.casefold()


class StatusBadgeDelegate(QStyledItemDelegate):
    """Draw a compact, text-only status pill without any emoji or icon."""

    COLORS = {
        RowStatus.NEW: ("#DCFCE7", "#166534"),
        RowStatus.DELETED: ("#FEE2E2", "#991B1B"),
        RowStatus.MODIFIED: ("#FEF3C7", "#92400E"),
        RowStatus.FIRST: ("#DBEAFE", "#1D4ED8"),
        RowStatus.UNCHANGED: ("#F1F5F9", "#475569"),
    }

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        painter.save()
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, option.palette.highlight())
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(option.rect, HOVER_ROW)
        elif index.row() % 2:
            painter.fillRect(option.rect, ALT_ROW)
        else:
            painter.fillRect(option.rect, BASE_ROW)

        status_value = index.data(Qt.ItemDataRole.UserRole)
        try:
            status = RowStatus(status_value)
        except (TypeError, ValueError):
            status = RowStatus.UNCHANGED
        text = index.data(Qt.ItemDataRole.DisplayRole) or ""
        background, foreground = self.COLORS[status]

        font = option.font
        font.setBold(False)
        font.setPointSizeF(max(8.0, font.pointSizeF()))
        painter.setFont(font)
        metrics = QFontMetrics(font)
        text_width = metrics.horizontalAdvance(str(text))
        pill_width = min(option.rect.width() - 16, text_width + 20)
        pill_height = 22
        pill = option.rect.adjusted(8, 0, 0, 0)
        pill.setWidth(max(34, pill_width))
        pill.setHeight(pill_height)
        pill.moveTop(option.rect.top() + (option.rect.height() - pill_height) // 2)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(background))
        painter.drawRoundedRect(pill, 11, 11)
        painter.setPen(QColor(foreground))
        painter.drawText(
            pill.adjusted(9, 0, -9, 0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            str(text),
        )
        painter.restore()


class ResultsTable(QTableView):
    """A table view that paints a helpful placeholder when it has no rows."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._placeholder = "输入关键字并开始搜索"
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(32)
        self.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header = self.horizontalHeader()
        header.setHighlightSections(False)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSortIndicatorShown(True)
        self.setSortingEnabled(False)
        self.setItemDelegateForColumn(0, StatusBadgeDelegate(self))

    def set_placeholder(self, text: str) -> None:
        if text != self._placeholder:
            self._placeholder = text
            self.viewport().update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        model = self.model()
        if model is None or model.rowCount() != 0:
            return
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        font = self.font()
        font.setPointSizeF(max(9.5, font.pointSizeF()))
        painter.setFont(font)
        painter.setPen(QColor("#94A3B8"))
        painter.drawText(
            self.viewport().rect().adjusted(30, 30, -30, -30),
            Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
            self._placeholder,
        )
        painter.end()
