"""触摸事件分层滚动与最小窗口布局的回归测试。

offscreen 平台没有真实触摸设备，``enable_kinetic_scrolling()`` 也会主动跳过
（QScroller 不安装），因此这里把 touch 事件直接投递到
``MouseWheelScrollFilter.eventFilter``，只验证过滤器本身的分层逻辑；落点定位
仍然走真实的 ``QApplication.widgetAt``，保证坐标判定没有被 mock 掉。
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from typing import Sequence

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import (
    QEvent,
    QPoint,
    QPointF,
    QSettings,
    Qt,
    QStringListModel,
)
from PyQt6.QtGui import QEventPoint, QTouchEvent
from PyQt6.QtWidgets import (
    QApplication,
    QLabel,
    QScrollBar,
    QSizePolicy,
    QTableView,
    QWidget,
)

from file_searcher.main_window import (
    MainWindow,
    MouseWheelScrollFilter,
    PlainPage,
    RunTabs,
    ScrollPage,
    install_page_wheel_scrolling,
)

_TOUCH_STATES = {
    QEvent.Type.TouchBegin: QEventPoint.State.Pressed,
    QEvent.Type.TouchUpdate: QEventPoint.State.Updated,
    QEvent.Type.TouchEnd: QEventPoint.State.Released,
    QEvent.Type.TouchCancel: QEventPoint.State.Released,
}


def _touch_event(
    event_type: QEvent.Type, coords: Sequence[tuple[float, float]]
) -> QTouchEvent:
    """构造 touch 事件；坐标为屏幕全局坐标，供过滤器定位滚动目标。"""

    state = _TOUCH_STATES[event_type]
    points = [
        QEventPoint(index, state, QPointF(x, y), QPointF(x, y))
        for index, (x, y) in enumerate(coords)
    ]
    return QTouchEvent(event_type, None, Qt.KeyboardModifier.NoModifier, points)


class TestTouchScrollFilter(unittest.TestCase):
    """触摸过滤器用例：共用 app 与事件投递 / 拖动辅助函数。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _deliver(
        self,
        flt: MouseWheelScrollFilter,
        target: QWidget,
        event_type: QEvent.Type,
        coords: Sequence[tuple[float, float]],
    ) -> tuple[bool, QTouchEvent]:
        """投递一次 touch 事件，返回（过滤器是否消耗, 事件对象）。"""

        event = _touch_event(event_type, coords)
        consumed = bool(flt.eventFilter(target, event))
        return consumed, event

    def _drag(
        self,
        flt: MouseWheelScrollFilter,
        target: QWidget,
        gx: int,
        gy: int,
        steps: int,
        bars: Sequence[QScrollBar],
    ) -> list[tuple[int, ...]]:
        """单指连续上滑，返回每一步之后各滚动条的值。"""

        self._deliver(flt, target, QEvent.Type.TouchBegin, [(gx, gy)])
        samples: list[tuple[int, ...]] = []
        for step in range(1, steps + 1):
            self._deliver(
                flt, target, QEvent.Type.TouchUpdate, [(gx, gy - 20 * step)]
            )
            samples.append(tuple(bar.value() for bar in bars))
        self._deliver(flt, target, QEvent.Type.TouchEnd, [(gx, gy - 20 * steps)])
        return samples

    def _make_list_page(
        self,
    ) -> tuple[ScrollPage, QTableView, MouseWheelScrollFilter]:
        """构造一个内含 200 行表格的滚动页并装好过滤器。"""

        page = ScrollPage()
        page.resize(420, 220)
        view = QTableView(page.content)
        view.setModel(QStringListModel([f"row-{index}" for index in range(200)]))
        view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        view.setFixedHeight(150)
        page.layout.addWidget(view)
        for index in range(8):
            page.layout.addWidget(QLabel(f"padding-{index}"))
        page.show()
        install_page_wheel_scrolling(page)
        self.app.processEvents()
        flt = getattr(page, "_wheel_filter", None)
        self.assertIsInstance(flt, MouseWheelScrollFilter)
        self.addCleanup(page.hide)
        return page, view, flt

    def test_single_finger_drag_scrolls_inner_list_only(self) -> None:
        """单指拖内层列表：列表滚动，页面滚动条保持 0。"""

        page, view, flt = self._make_list_page()
        list_bar = view.verticalScrollBar()
        page_bar = page.verticalScrollBar()
        self.assertGreater(list_bar.maximum(), 0)
        self.assertGreater(page_bar.maximum(), 0)
        list_bar.setValue(0)
        page_bar.setValue(0)
        center = view.viewport().mapToGlobal(view.viewport().rect().center())
        samples = self._drag(
            flt,
            view.viewport(),
            center.x(),
            center.y(),
            3,
            [list_bar, page_bar],
        )
        self.assertGreater(samples[-1][0], 0, "内层列表没有滚动")
        self.assertEqual({value for _, value in samples}, {0}, "列表的滑动带动了外层页面")

    def test_single_finger_drag_scrolls_blank_page(self) -> None:
        """单指拖页面空白区：页面滚动条随之变化。"""

        page = ScrollPage()
        page.resize(420, 400)
        for index in range(40):
            page.layout.addWidget(QLabel(f"纯文本-{index}"))
        page.show()
        install_page_wheel_scrolling(page)
        self.app.processEvents()
        flt = getattr(page, "_wheel_filter", None)
        self.assertIsInstance(flt, MouseWheelScrollFilter)
        self.addCleanup(page.hide)

        bar = page.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        target: QWidget | None = None
        for label in page.content.findChildren(QLabel):
            global_pos = label.mapToGlobal(label.rect().center())
            if QApplication.widgetAt(global_pos) is label:
                target = label
                break
        self.assertIsNotNone(target, "找不到一个可由 widgetAt 定位的空白区标签")
        assert target is not None  # 仅供静态类型收窄。

        bar.setValue(0)
        global_pos = target.mapToGlobal(target.rect().center())
        samples = self._drag(flt, target, global_pos.x(), global_pos.y(), 3, [bar])
        self.assertGreater(samples[-1][0], 0, "拖动页面空白区没有滚动页面")

    def test_multi_touch_begin_is_ignored(self) -> None:
        """多指 TouchBegin 被放行且不动滚动条；单指转多指的 update 也显式 ignore。"""

        page, view, flt = self._make_list_page()
        list_bar = view.verticalScrollBar()
        page_bar = page.verticalScrollBar()
        list_bar.setValue(0)
        page_bar.setValue(0)
        center = view.viewport().mapToGlobal(view.viewport().rect().center())
        two_points = [
            (center.x(), center.y()),
            (center.x() + 30, center.y() + 30),
        ]

        consumed, event = self._deliver(
            flt, view.viewport(), QEvent.Type.TouchBegin, two_points
        )
        self.assertFalse(consumed, "多指 TouchBegin 应放行给平台")
        self.assertFalse(event.isAccepted(), "多指 TouchBegin 应显式 ignore")
        self.assertEqual(list_bar.value(), 0)
        self.assertEqual(page_bar.value(), 0)

        # 先来一次单指 Begin 建立落点，再投递单指转多指的中间态 Update。
        self._deliver(
            flt, view.viewport(), QEvent.Type.TouchBegin, [two_points[0]]
        )
        _, update_event = self._deliver(
            flt, view.viewport(), QEvent.Type.TouchUpdate, two_points
        )
        self.assertFalse(update_event.isAccepted(), "多指 TouchUpdate 应显式 ignore")
        self.assertEqual(list_bar.value(), 0)
        self.assertEqual(page_bar.value(), 0)
        self._deliver(
            flt, view.viewport(), QEvent.Type.TouchEnd, [two_points[0]]
        )

    def test_touch_on_header_targets_table_body_scrollbar(self) -> None:
        """表头上的落点要定位到表体滚动条，不能停在表头自己的空滚动条上。"""

        _page, view, flt = self._make_list_page()
        header = view.horizontalHeader()
        global_pos = header.mapToGlobal(header.rect().center())
        bar = flt._touch_scroll_bar(
            QPoint(int(global_pos.x()), int(global_pos.y()))
        )
        self.assertIs(
            bar,
            view.verticalScrollBar(),
            "表头上的触摸被误判到表头自身的空滚动条",
        )


class TestMinimumLayout(unittest.TestCase):
    """最小尺寸不得因为列表 / 进度区回归而撑破窗口。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_run_tabs_and_plain_page_minimums(self) -> None:
        self.assertEqual(RunTabs().minimumHeight(), 190)
        self.assertEqual(PlainPage().minimumSizeHint().height(), 0)

    def test_main_window_minimum_size_hint_stays_small(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            settings = QSettings(
                str(base / "settings.ini"), QSettings.Format.IniFormat
            )
            window = MainWindow(
                database_path=base / "history.db",
                settings=settings,
                favorites_root=base / "favorites",
            )
            try:
                window.show()
                self.app.processEvents()
                self.assertLess(window.minimumSizeHint().height(), 300)
            finally:
                window._really_quit = True
                window.close()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
