"""Tests for the tab consolidation and the new filter / record features."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import (
    QDateTime,
    QEventLoop,
    QPoint,
    QPointF,
    QSettings,
    QTimer,
    Qt,
)
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel

from file_searcher.core import (
    ResultRow,
    RowStatus,
    ScanStats,
    SearchOptions,
)
from file_searcher.database import HistoryDatabase
from file_searcher.main_window import MainWindow, WindowSizeDialog


def _row(path: Path, size: int, mtime: float, is_dir: bool = False) -> ResultRow:
    return ResultRow(
        path=str(path),
        name=path.name,
        directory=str(path.parent),
        size=size,
        mtime=mtime,
        status=RowStatus.NEW,
        present=True,
        is_dir=is_dir,
    )


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.settings = QSettings(
            str(self.base / "settings.ini"), QSettings.Format.IniFormat
        )
        self.window = MainWindow(
            database_path=self.base / "history.db",
            settings=self.settings,
            favorites_root=self.base / "favorites",
        )
        self.window.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        for worker in (self.window.worker, self.window._task_worker):
            if worker is not None:
                worker.stop()
                worker.wait(5000)
        self.window._really_quit = True
        self.window.close()
        self.app.processEvents()
        self.tmp.cleanup()


class StartupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_first_start_creates_default_favorite_folder(self) -> None:
        """首次启动不能因为“目录已存在”弹模态错误框而卡住。"""

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        window = MainWindow(
            database_path=base / "history.db",
            settings=QSettings(
                str(base / "settings.ini"), QSettings.Format.IniFormat
            ),
            favorites_root=base / "favorites",
        )
        try:
            window._refresh_favorites_folders()
            self.assertIsNotNone(window.favorites)
            folders = window.favorites.list_folders()
            self.assertEqual(len(folders), 1)
            self.assertTrue(window.favorites.folder_dir(folders[0]).is_dir())
        finally:
            window._really_quit = True
            window.close()
            self.app.processEvents()


class TabLayoutTests(_Base):
    def test_five_tabs_and_subpages(self) -> None:
        self.assertEqual(self.window.tabs.count(), 5)
        keys = self.window._tab_order_keys()
        self.assertEqual(keys, ["search", "copy", "records", "schedule", "favorites"])
        # 搜索页：搜索参数 / 搜索结果
        self.assertEqual(self.window.search_segments.count(), 2)
        self.window._show_tab("results")
        self.assertEqual(self.window.search_segments.current_index(), 1)
        self.assertEqual(self.window.search_stack.currentIndex(), 1)
        self.assertIs(
            self.window.search_stack.currentWidget(), self.window.results_page
        )
        self.window._show_tab("settings")
        self.assertEqual(self.window.search_segments.current_index(), 0)
        # 复制页：复制参数 / 复制结果（复制记录已统一到记录页）
        self.assertEqual(self.window.copy_segments.count(), 2)
        self.window._show_tab("copy_results")
        self.assertEqual(self.window.copy_segments.current_index(), 1)
        self.assertEqual(self.window.copy_stack.currentIndex(), 1)
        self.window._show_tab("copy_runs")
        self.assertEqual(
            self.window.tabs.tabBar().tabData(self.window.tabs.currentIndex()),
            "records",
        )
        self.assertEqual(self.window.records_stack.currentIndex(), 1)
        # 记录页：搜索记录 / 复制记录 / 定时任务记录
        self.window._show_tab("schedule_runs")
        self.assertEqual(
            self.window.tabs.tabBar().tabData(self.window.tabs.currentIndex()),
            "records",
        )
        self.assertEqual(self.window.records_stack.currentIndex(), 2)
        # 免打扰不再独立成页，而是定时任务页的可折叠卡片
        self.window._show_tab("quiet")
        self.app.processEvents()
        self.assertEqual(
            self.window.tabs.tabBar().tabData(self.window.tabs.currentIndex()),
            "schedule",
        )
        self.assertTrue(self.window.quiet_toggle.isChecked())
        self.assertTrue(self.window.quiet_card.isVisible())
        # 卡片属于定时任务页（不是独立标签），复选框即可原地收起/展开。
        self.window.quiet_toggle.setChecked(False)
        self.app.processEvents()
        self.assertFalse(self.window.quiet_card.isVisible())
        self.window.quiet_toggle.setChecked(True)
        self.app.processEvents()
        self.assertTrue(self.window.quiet_card.isVisible())
        self.assertTrue(self.window.quiet_card.parent().isAncestorOf(self.window.quiet_table))

    def test_ctrl_positions_follow_the_displayed_order(self) -> None:
        self.window.tabs.tabBar().moveTab(0, 4)
        self.app.processEvents()
        self.assertEqual(
            self.window._tab_order_keys(),
            ["copy", "records", "schedule", "favorites", "search"],
        )
        self.window._show_tab_at(1)
        self.assertEqual(
            self.window.tabs.tabBar().tabData(self.window.tabs.currentIndex()),
            "copy",
        )
        self.window._show_tab_at(5)
        self.assertEqual(
            self.window.tabs.tabBar().tabData(self.window.tabs.currentIndex()),
            "search",
        )


class FilterTests(_Base):
    def _save(self) -> None:
        rows = [
            _row(self.root / "a.txt", 500, 1_700_000_000.0),
            _row(self.root / "b.jpg", 50_000, 1_700_100_000.0),
            _row(self.root / "c.pdf", 5_000_000, 1_700_200_000.0),
            _row(self.root / "docs", 0, 1_700_050_000.0, is_dir=True),
        ]
        self.window.database.save_search(
            options=SearchOptions(root=str(self.root), term="x"),
            started_at="2026-01-01T10:00:00+08:00",
            finished_at="2026-01-01T10:00:01+08:00",
            duration_ms=10,
            stats=ScanStats(),
            rows=rows,
            compared_ids=(),
            canceled=False,
        )
        self.window._refresh_history()
        self.window._load_history_record(self.window.database.list_searches()[0].id)

    def test_type_suffix_size_and_time_filters_combine(self) -> None:
        self._save()
        self.window._apply_result_filters()
        bar = self.window.result_filter_bar
        self.assertEqual(self.window.results_model.rowCount(), 4)

        bar.kind_combo.setCurrentIndex(bar.kind_combo.findData("files"))
        self.window._apply_result_filters()
        self.assertEqual(self.window.results_model.rowCount(), 3)

        bar.kind_combo.setCurrentIndex(bar.kind_combo.findData("folders"))
        self.window._apply_result_filters()
        self.assertEqual(self.window.results_model.rowCount(), 1)

        bar.clear()
        bar.suffix_edit.setText(".txt, .pdf")
        self.window._apply_result_filters()
        self.assertEqual(self.window.results_model.rowCount(), 2)

        bar.clear()
        bar.size_checkbox.setChecked(True)
        bar.size_mode_combo.setCurrentIndex(bar.size_mode_combo.findData("gt"))
        bar.size_unit_combo.setCurrentIndex(0)  # KB
        bar.size_min_spin.setValue(10)
        self.window._apply_result_filters()
        self.assertEqual(self.window.results_model.rowCount(), 2)

        bar.size_mode_combo.setCurrentIndex(bar.size_mode_combo.findData("between"))
        bar.size_unit_combo.setCurrentIndex(1)  # MB
        bar.size_min_spin.setValue(0.001)
        bar.size_max_spin.setValue(0.1)
        self.window._apply_result_filters()
        self.assertEqual(self.window.results_model.rowCount(), 1)

        bar.clear()
        bar.mtime_checkbox.setChecked(True)
        bar.mtime_from_edit.setDateTime(
            QDateTime.fromSecsSinceEpoch(1_700_080_000)
        )
        bar.mtime_to_edit.setDateTime(QDateTime.fromSecsSinceEpoch(1_700_150_000))
        self.window._apply_result_filters()
        self.assertTrue(bar.is_active())
        self.assertLess(self.window.results_model.rowCount(), 4)
        bar.clear()
        self.window._apply_result_filters()
        self.assertEqual(self.window.results_model.rowCount(), 4)
        self.assertFalse(bar.is_active())


class ScheduleRecordTests(_Base):
    def _run_task(self, task_id: int) -> None:
        task = self.window.database.get_scheduled_task(task_id)
        self.window._refresh_scheduled_tasks(select_id=task_id)
        self.window._run_task(task)
        worker = self.window._task_worker
        self.assertIsNotNone(worker)
        loop = QEventLoop()
        worker.finished.connect(loop.quit)
        QTimer.singleShot(15000, loop.quit)
        loop.exec()
        QTest.qWait(150)
        self.app.processEvents()

    def test_schedule_snapshots_are_never_merged(self) -> None:
        (self.root / "a.txt").write_text("a", encoding="utf-8")
        # 打开“合并”，手动搜索会被合并成一条
        self.window.merge_history_checkbox.setChecked(True)
        task_id = self.window.database.create_scheduled_task(
            SearchOptions(root=str(self.root), term="txt"), interval_minutes=1
        )
        for name in ("b.txt", "c.txt"):
            (self.root / name).write_text(name, encoding="utf-8")
            self._run_task(task_id)

        records = self.window.database.list_searches()
        self.assertEqual(len(records), 2)
        self.assertTrue(all(record.source == "schedule" for record in records))
        self.assertTrue(all(record.task_id == task_id for record in records))
        self.assertEqual(self.window.database.count_searches("schedule"), 2)
        self.assertEqual(self.window.database.count_searches("manual"), 0)
        self.assertEqual(self.window.database.find_merge_target(
            SearchOptions(root=str(self.root), term="txt")
        ), None)

        runs = self.window.database.list_scheduled_task_runs()
        self.assertEqual(
            {run.snapshot_id for run in runs}, {record.id for record in records}
        )

    def test_history_source_filter(self) -> None:
        (self.root / "a.txt").write_text("a", encoding="utf-8")
        self.window.database.save_search(
            options=SearchOptions(root=str(self.root), term="txt"),
            started_at="2026-01-01T10:00:00+08:00",
            finished_at="2026-01-01T10:00:01+08:00",
            duration_ms=10,
            stats=ScanStats(),
            rows=[_row(self.root / "a.txt", 1, 1_700_000_000.0)],
            compared_ids=(),
            canceled=False,
        )
        task_id = self.window.database.create_scheduled_task(
            SearchOptions(root=str(self.root), term="txt"), interval_minutes=1
        )
        self._run_task(task_id)

        combo = self.window.history_source_combo
        combo.setCurrentIndex(combo.findData("schedule"))
        self.app.processEvents()
        self.assertEqual(len(self.window._history_groups), 1)
        self.assertEqual(self.window._history_groups[0].scheduled_count, 1)
        self.assertEqual(self.window._history_groups[0].count, 1)

        combo.setCurrentIndex(combo.findData("manual"))
        self.app.processEvents()
        self.assertEqual(self.window._history_groups[0].scheduled_count, 0)

        combo.setCurrentIndex(combo.findData("all"))
        self.app.processEvents()
        self.assertEqual(self.window._history_groups[0].count, 2)


class CollapseTests(_Base):
    """分类栏有收起/展开按钮；分组可逐级展开，但没有全部展开/全部折叠按钮。"""

    def _save_history(self, term: str = "txt", day: int = 1) -> int:
        (self.root / "a.txt").write_text("a", encoding="utf-8")
        return self.window.database.save_search(
            options=SearchOptions(root=str(self.root), term=term),
            started_at=f"2026-01-0{day}T10:00:00+08:00",
            finished_at=f"2026-01-0{day}T10:00:01+08:00",
            duration_ms=10,
            stats=ScanStats(),
            rows=[_row(self.root / "a.txt", 1, 1_700_000_000.0)],
            compared_ids=(),
            canceled=False,
        )

    def test_category_panels_have_collapse_button(self) -> None:
        for panel, splitter in (
            (self.window.favorites_panel, self.window.favorites_splitter),
            (self.window.history_panel, self.window.history_splitter),
        ):
            self.assertTrue(hasattr(panel, "toggle_button"))
            self.assertFalse(panel.is_collapsed())
            self.assertEqual(splitter.handleWidth(), 10)

        # 旧的“全部展开 / 全部折叠”按钮已移除。
        for name in (
            "expand_all_history_button",
            "collapse_all_history_button",
            "favorites_expand_button",
            "history_expand_button",
        ):
            self.assertFalse(hasattr(self.window, name))

    def test_category_panel_can_collapse_and_expand(self) -> None:
        self.window.show()
        self.window._show_tab("favorites")
        self.app.processEvents()
        panel = self.window.favorites_panel
        splitter = self.window.favorites_splitter
        expanded_width = splitter.sizes()[0]
        self.assertGreater(expanded_width, 1)

        panel.toggle_button.click()
        self.app.processEvents()
        self.assertTrue(panel.is_collapsed())
        self.assertLessEqual(splitter.sizes()[0], panel.COLLAPSED_WIDTH + 2)
        self.assertFalse(self.window.favorites_folder_list.isVisible())

        panel.toggle_button.click()
        self.app.processEvents()
        self.assertFalse(panel.is_collapsed())
        self.assertGreaterEqual(splitter.sizes()[0], 120)
        self.assertEqual(splitter.handleWidth(), 10)

    def test_history_groups_expand_without_expand_all(self) -> None:
        record_id = self._save_history()
        self._save_history(term="txt", day=2)
        self.assertNotEqual(
            record_id, max(record.id for record in self.window.database.list_searches())
        )
        self.window._show_tab("records")
        self.window._refresh_history()

        tree = self.window.history_tree
        self.assertEqual(tree.topLevelItemCount(), 1)
        self.assertTrue(tree.rootIsDecorated())
        self.assertTrue(tree.itemsExpandable())
        item = tree.topLevelItem(0)
        self.assertFalse(item.isExpanded())
        self.assertEqual(item.childCount(), 2)
        self.assertIs(tree.currentItem(), item)
        self.assertGreater(self.window.history_runs_table.rowCount(), 0)

        # 分组可以单独展开 / 折叠，展开状态记进设置。
        tree.expandItem(item)
        self.app.processEvents()
        self.assertTrue(item.isExpanded())
        key = str(item.data(0, Qt.ItemDataRole.UserRole))
        self.assertIn(key, self.window._expanded_groups)
        tree.collapseItem(item)
        self.app.processEvents()
        self.assertNotIn(key, self.window._expanded_groups)

        # 双击运行子项加载那一次的快照。
        child = item.child(1)
        child_id = int(child.data(0, Qt.ItemDataRole.UserRole + 1))
        self.window._on_history_double_clicked(child)
        self.app.processEvents()
        run = self.window._runs[self.window.results_tabs.current_key()]
        self.assertEqual(run.payload.get("viewing_id"), child_id)

        # 双击分组加载该组最近一次运行的快照。
        item = tree.topLevelItem(0)
        latest_id = max(
            record.id for record in self.window._history_groups[0].records
        )
        self.window._on_history_double_clicked(item)
        self.app.processEvents()
        run = self.window._runs[self.window.results_tabs.current_key()]
        self.assertEqual(run.payload.get("viewing_id"), latest_id)


class WindowGeometryTests(_Base):
    """窗口位置与大小自动记录并在下次启动时恢复。"""

    def _open(self) -> MainWindow:
        window = MainWindow(
            database_path=self.base / "history.db",
            settings=self.settings,
            favorites_root=self.base / "favorites",
        )
        self.addCleanup(self._dispose, window)
        return window

    def _dispose(self, window: MainWindow) -> None:
        window._really_quit = True
        window.close()
        self.app.processEvents()

    def test_window_position_and_size_are_saved_and_restored(self) -> None:
        screen = self.app.primaryScreen().availableGeometry()
        first = self._open()
        first.show()
        self.app.processEvents()
        first.move(screen.left() + 140, screen.top() + 90)
        first.resize(920, 640)
        self.app.processEvents()
        saved_rect = first.normal_window_rect()
        self.assertGreaterEqual(saved_rect[2], 900)
        self.assertGreaterEqual(saved_rect[3], 640)
        first._save_settings()
        self.settings.sync()
        self.assertEqual(self.settings.value("window/width", 0, type=int), 920)
        self.assertEqual(self.settings.value("window/height", 0, type=int), 640)
        self.assertEqual(self.settings.value("window/x", None, type=int), saved_rect[0])
        self.assertEqual(self.settings.value("window/y", None, type=int), saved_rect[1])
        self._dispose(first)

        second = self._open()
        # 在显示前恢复（与真实启动一致），保存的矩形在首次显示后生效。
        self.assertIsNotNone(second._pending_window_rect)
        second.show()
        self.app.processEvents()
        self.assertIsNone(second._pending_window_rect)
        actual = second.normal_window_rect()
        self.assertGreaterEqual(actual[2], 760)
        self.assertGreaterEqual(actual[3], 440)
        # 之后保存的是窗口真实尺寸，可以再次原样恢复。
        second._save_settings()
        self.settings.sync()
        self.assertEqual(self.settings.value("window/width", 0, type=int), actual[2])
        self.assertEqual(self.settings.value("window/height", 0, type=int), actual[3])

    def test_offscreen_rect_is_pulled_back_on_screen(self) -> None:
        window = self._open()
        screen = self.app.primaryScreen().availableGeometry()
        rect = window.window_rect_on_screen(
            (screen.right() + 500, screen.bottom() + 500, 900, 600)
        )
        x, y, width, height = rect
        self.assertGreaterEqual(width, 760)
        self.assertGreaterEqual(height, 440)
        self.assertLessEqual(x + width, screen.right() + 1)
        self.assertLessEqual(y + height, screen.bottom() + 1)
        # 太小的保存值按最小尺寸打开。
        _, _, small_width, small_height = window.window_rect_on_screen((0, 0, 10, 10))
        self.assertEqual((small_width, small_height), (760, 440))

    def test_geometry_is_saved_live_without_closing(self) -> None:
        window = self._open()
        window.show()
        self.app.processEvents()
        window.resize(880, 620)
        self.app.processEvents()
        QTest.qWait(900)
        self.app.processEvents()
        self.assertEqual(self.settings.value("window/width", 0, type=int), 880)
        self.assertEqual(self.settings.value("window/height", 0, type=int), 620)


class MultiTaskTests(_Base):
    """多个搜索 / 复制任务同时运行：各自一个标签页，关闭标签页即停止。"""

    def _wait(self, workers, timeout: int = 15000) -> None:
        pending = [worker for worker in workers if worker is not None]
        loop = QEventLoop()
        QTimer.singleShot(timeout, loop.quit)
        for worker in pending:
            worker.finished.connect(loop.quit)
        loop.exec()
        QTest.qWait(250)
        self.app.processEvents()

    def _start_search(self, term: str) -> str:
        self.window.root_edit.setText(str(self.root))
        self.window.query_edit.setText(term)
        self.window.start_search()
        key = self.window.results_tabs.current_key()
        self.assertTrue(key)
        return key

    def test_two_searches_run_in_parallel_in_separate_tabs(self) -> None:
        (self.root / "a.txt").write_text("a", encoding="utf-8")
        (self.root / "b.md").write_text("b", encoding="utf-8")
        first = self._start_search("txt")
        first_run = self.window._runs[first]
        second = self._start_search("md")
        second_run = self.window._runs[second]
        self.assertNotEqual(first, second)
        self.assertIsNot(first_run.worker, second_run.worker)
        self.assertEqual(len(self.window._runs_of("search")), 2)
        self._wait([first_run.worker, second_run.worker])
        self.assertTrue(first_run.model is not None)
        self.assertTrue(second_run.model is not None)
        self.assertNotEqual(
            [row.name for row in [first_run.model.row_at(0)]],
            [row.name for row in [second_run.model.row_at(0)]],
        )
        self.assertEqual(self.window.database.count_searches(), 2)

    def test_scheduled_task_run_shows_tagged_tab(self) -> None:
        (self.root / "a.txt").write_text("a", encoding="utf-8")
        task_id = self.window.database.create_scheduled_task(
            SearchOptions(root=str(self.root), term="txt"), interval_minutes=1
        )
        before = set(self.window._runs)
        task = self.window.database.get_scheduled_task(task_id)
        self.window._run_task(task)
        self.app.processEvents()
        added = set(self.window._runs) - before
        self.assertEqual(len(added), 1)
        key = added.pop()
        run = self.window._runs[key]
        self.assertTrue(run.automated)
        self.assertTrue(run.is_search)
        self.assertEqual(run.task_id, task_id)
        page = run.page
        self.assertIsNotNone(page)
        # 定时任务的标签页有“定时任务”标识，标题以“定时”开头。
        texts = [
            child.text()
            for child in page.findChildren(QLabel)
            if child.objectName() == "RunTag"
        ]
        self.assertEqual(texts, ["定时任务"])
        index = self.window.results_tabs.index_of(key)
        self.assertTrue(self.window.results_tabs.tabText(index).startswith("定时"))
        self._wait([run.worker])
        self.assertFalse(run.active)
        self.assertTrue(
            self.window.results_tabs.tabText(index).startswith("定时"),
            self.window.results_tabs.tabText(index),
        )

    def test_two_copies_run_in_parallel_and_close_stops(self) -> None:
        source = self.base / "source"
        source.mkdir()
        for index in range(60):
            (source / f"f{index}.txt").write_text("x" * 2048, encoding="utf-8")
        self.window.copy_source_edit.setText(str(source))
        self.window.copy_mode_combo.setCurrentIndex(
            self.window.copy_mode_combo.findData("flatten")
        )
        keys = []
        for name in ("dest-one", "dest-two"):
            self.window.copy_destination_edit.setText(str(self.base / name))
            self.window.copy_task_name_edit.setText(name)
            self.window._start_copy()
            keys.append(self.window.copy_results_tabs.current_key())
        self.assertEqual(len(set(keys)), 2)
        other = self.base / "other"
        other.mkdir()
        (other / "only.txt").write_text("o", encoding="utf-8")
        self.window.copy_source_edit.setText(str(other))
        self.window.copy_destination_edit.setText(str(self.base / "dest-three"))
        self.window._start_copy()
        keys.append(self.window.copy_results_tabs.current_key())
        active = [run for run in self.window._runs_of("copy") if run.active]
        self.assertEqual(len(active), 3)
        self.assertGreater(len({id(run.worker) for run in active}), 1)
        # 关闭标签页 = 停止任务：确认后线程被停止、标签页被移除。
        self.window._confirm = lambda *args, **kwargs: True
        victim = keys[0]
        self.window._on_copy_tab_close_requested(victim)
        self.app.processEvents()
        self._wait([self.window._runs[key].worker for key in keys[1:]])
        self.assertNotIn(victim, self.window._runs)
        self.assertNotIn(victim, self.window.copy_results_tabs.keys())
        for key in keys[1:]:
            self.assertIn(key, self.window.copy_results_tabs.keys())
        self.assertGreaterEqual(len(self.window.database.list_copy_runs()), 3)

    def test_filters_moved_into_buttons(self) -> None:
        # 筛选控件收进弹层按钮：页面上只留一个“筛选”按钮，不常驻占位。
        for button in (
            self.window.result_filter_button,
            self.window.copy_result_filter_button,
            self.window.copy_run_filter_button,
            self.window.history_filter_button,
        ):
            self.assertFalse(button.popup.isVisible())
            self.assertEqual(button.text(), "筛选")
        self.assertFalse(self.window.result_filter_bar.isVisible())
        self.window._show_tab("results")
        self.app.processEvents()
        self.assertFalse(self.window.result_filter_bar.isVisible())
        self.assertTrue(self.window.result_filter_button.isVisible())

    def test_history_keyword_filter_uses_button(self) -> None:
        (self.root / "a.txt").write_text("a", encoding="utf-8")
        for term in ("alpha", "beta"):
            self.window.database.save_search(
                options=SearchOptions(root=str(self.root), term=term),
                started_at="2026-01-01T10:00:00+08:00",
                finished_at="2026-01-01T10:00:01+08:00",
                duration_ms=10,
                stats=ScanStats(),
                rows=[_row(self.root / "a.txt", 1, 1_700_000_000.0)],
                compared_ids=(),
                canceled=False,
            )
        self.window._refresh_history()
        self.assertEqual(len(self.window._history_groups), 2)
        self.window.history_filter_bar.text_edit.setText("alpha")
        self.app.processEvents()
        self.assertEqual(len(self.window._history_groups), 1)
        self.assertEqual(self.window._history_groups[0].query, "alpha")
        self.window.history_filter_bar.clear()
        self.app.processEvents()
        self.assertEqual(len(self.window._history_groups), 2)


class WindowLayoutTests(_Base):
    """最小窗口大小、下一次显示的窗口布局，以及各页面滚轮滚动。"""

    def test_minimum_window_size_is_configurable_and_persisted(self) -> None:
        first = self.window
        first.apply_window_layout(minimum_size=(900, 520), rect=(140, 100, 980, 640))
        self.settings.sync()
        screen = self.app.primaryScreen().availableGeometry()
        expected_min = (min(900, screen.width()), min(520, screen.height()))
        self.assertEqual(
            (first.minimumWidth(), first.minimumHeight()), expected_min
        )
        self.assertLessEqual(first.minimumHeight(), 520)
        self.assertEqual(self.settings.value("window/min_width", 0, type=int), 900)
        self.assertEqual(self.settings.value("window/min_height", 0, type=int), 520)
        self.assertEqual(
            self.settings.value("window/next/width", 0, type=int), 980
        )
        self.assertEqual(first.planned_window_rect(), (140, 100, 980, 640))

        self.window = MainWindow(
            database_path=self.base / "second.db",
            settings=self.settings,
            favorites_root=self.base / "favorites2",
        )
        try:
            self.assertEqual(
                (self.window.minimumWidth(), self.window.minimumHeight()),
                expected_min,
            )
            self.assertEqual(self.window._pending_window_rect[:2], (140, 100))
        finally:
            self.window._really_quit = True
            self.window.close()
            self.app.processEvents()
            self.window = first

    def test_use_current_rect_clears_manual_layout(self) -> None:
        self.window.apply_window_layout(rect=(10, 20, 900, 600), maximized=False)
        self.settings.sync()
        self.assertIsNotNone(self.window._saved_next_rect())
        self.window.apply_window_layout(use_current=True)
        self.settings.sync()
        self.assertIsNone(self.window._saved_next_rect())

    def test_window_size_dialog_preview_tracks_values(self) -> None:
        dialog = WindowSizeDialog(
            self.window,
            minimum=(800, 480),
            rect=(100, 80, 1000, 620),
        )
        try:
            dialog.show()
            self.app.processEvents()
            self.assertEqual(dialog.preview.rect().size().width() > 0, True)
            self.assertEqual(dialog.minimum_size(), (800, 480))
            self.assertEqual(dialog.window_rect(), (100, 80, 1000, 620))
            dialog.width_spin.setValue(1200)
            dialog.height_spin.setValue(760)
            self.app.processEvents()
            self.assertEqual(dialog.preview.rect().width(), 1200)
            # 最小尺寸不能大于当前窗口大小。
            dialog.min_width_spin.setValue(1400)
            self.app.processEvents()
            self.assertGreaterEqual(dialog.window_rect()[2], 1400)
            dialog._reset_defaults()
            self.app.processEvents()
            self.assertEqual(dialog.minimum_size(), (760, 440))
            self.assertGreaterEqual(dialog.window_rect()[2], 760)
        finally:
            dialog.reject()
            dialog.deleteLater()
            self.app.processEvents()

    def test_every_tab_can_scroll_with_the_wheel(self) -> None:
        self.window.resize(800, 470)
        self.app.processEvents()
        areas = []
        for page in (
            self.window.search_params_page,
            self.window.copy_params_scroll,
            self.window.schedule_tab,
        ):
            areas.append(page)
        for area in areas:
            self.assertTrue(hasattr(area, "verticalScrollBar"))
        # 滚动页里的卡片也能把滚轮转给页面（滚轮滚动不再只在列表内部生效）。
        self.window._show_tab("schedule")
        self.app.processEvents()
        area = self.window.schedule_tab
        area.resize(760, 320)
        self.app.processEvents()
        target = self.window.quiet_section
        wheel = QWheelEvent(
            QPointF(10, 10),
            QPointF(10, 10),
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        before = area.verticalScrollBar().value()
        QApplication.sendEvent(target, wheel)
        self.app.processEvents()
        self.assertGreater(area.verticalScrollBar().value(), before)

    def test_every_tab_page_is_scrollable(self) -> None:
        """搜索结果、复制、记录、收藏夹等页也各有滚动区，控件能上下移动。"""

        pages = (
            self.window.search_tab,
            self.window.results_page,
            self.window.copy_tab,
            self.window.records_tab,
            self.window.favorites_tab,
        )
        for page in pages:
            area = page.scroll_area
            self.assertTrue(area.widgetResizable())
            self.assertEqual(
                area.horizontalScrollBarPolicy(),
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff,
            )
            self.assertIsNotNone(area.widget())
        self.window.resize(760, 440)
        self.window._show_tab("search")
        self.app.processEvents()
        area = self.window.results_page.scroll_area
        self.assertGreaterEqual(area.verticalScrollBar().maximum(), 0)
        # 滚轮落在页面的普通标签上时交给页面滚动。
        self.window.search_params_page.resize(700, 260)
        self.app.processEvents()
        label = self.window.search_card.findChild(QLabel)
        self.assertIsNotNone(label)
        inner = self.window.search_params_page.verticalScrollBar()
        inner.setValue(0)
        if inner.maximum() > 0:
            wheel = QWheelEvent(
                QPointF(5, 5),
                QPointF(5, 5),
                QPoint(0, 0),
                QPoint(0, -120),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase,
                False,
            )
            QApplication.sendEvent(label, wheel)
            self.app.processEvents()
            self.assertGreater(inner.value(), 0)

    def test_filter_popup_opens_to_the_left(self) -> None:
        """筛选面板向左侧张开，不会越过窗口或屏幕右边缘。"""

        self.window.apply_window_layout(rect=(60, 40, 900, 600), maximized=False)
        self.window._show_tab("search")
        self.window._on_search_segment_changed(1)
        self.app.processEvents()
        button = self.window.result_filter_button
        button.open_popup()
        self.app.processEvents()
        try:
            popup = button.popup
            self.assertTrue(popup.isVisible())
            button_left = button.mapToGlobal(QPoint(0, 0)).x()
            button_right = button_left + button.width()
            self.assertLess(popup.x(), button_left)
            # 右边缘对齐按钮右边缘（弹出层的窗口边框只有几像素误差）。
            self.assertLessEqual(abs(popup.x() + popup.width() - button_right), 6)
        finally:
            button.close_popup()
            self.app.processEvents()

    def test_collapse_button_shows_text_on_first_show(self) -> None:
        """“收起”字样在第一次显示时就要出现，而不是空白。"""

        for panel in (self.window.favorites_panel, self.window.history_panel):
            self.assertFalse(panel.is_collapsed())
            self.assertIn("收起", panel.toggle_button.text())
        self.window._show_tab("favorites")
        self.app.processEvents()
        panel = self.window.favorites_panel
        self.assertTrue(panel.toggle_button.isVisible())
        panel.set_collapsed(True)
        self.app.processEvents()
        self.assertEqual(panel.toggle_button.text(), ">>")
        panel.set_collapsed(False)
        self.app.processEvents()
        self.assertIn("收起", panel.toggle_button.text())


class ListLayoutTests(_Base):
    """所有列表至少 400px、只上下滑动、文件名完整显示。"""

    def test_every_list_is_at_least_400px(self) -> None:
        tables = (
            self.window.schedule_list,
            self.window.copy_task_table,
            self.window.schedule_runs_list,
            self.window.copy_history_table,
            self.window.history_runs_table,
            self.window.favorite_files_table,
            self.window.history_tree,
            self.window.favorites_folder_list,
            self.window.quiet_table,
        )
        for view in tables:
            self.assertGreaterEqual(
                view.minimumHeight(),
                400,
                f"{type(view).__name__} 最小高度不足 400px",
            )

    def test_lists_never_move_sideways(self) -> None:
        from file_searcher.results_model import ResultsTable

        # 结果页与复制日志表用 PlainPage 里的 ResultsTable / QTableWidget。
        results = self.window.results_table
        for view in (results, self.window.schedule_list, self.window.history_tree):
            self.assertEqual(
                view.textElideMode(), Qt.TextElideMode.ElideNone
            )
        # 横向滚轮不会让列表左右移动。
        from PyQt6.QtGui import QWheelEvent

        for view in (results, self.window.schedule_list):
            bar = view.horizontalScrollBar()
            bar.setValue(0)
            wheel = QWheelEvent(
                QPointF(20, 20),
                QPointF(20, 20),
                QPoint(0, 0),
                QPoint(120, 0),
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase,
                False,
            )
            QApplication.sendEvent(view.viewport(), wheel)
            self.app.processEvents()
            self.assertEqual(bar.value(), 0, "列表被横向滚轮带着左右移动了")

    def test_long_file_name_is_not_elided(self) -> None:
        """最长的文件名必须完整显示：名称列按内容变宽。"""

        long_name = (
            "这是一个非常非常长的文件名用于确认名称列会完整显示"
            "而不是被省略号替换.txt"
        )
        (self.root / long_name).write_text("x", encoding="utf-8")
        (self.root / "short.txt").write_text("y", encoding="utf-8")
        self.window.root_edit.setText(str(self.root))
        self.window.query_edit.setText("txt")
        self.window.start_search()
        key = self.window.results_tabs.current_key()
        run = self.window._runs[key]
        loop = QEventLoop()
        QTimer.singleShot(15000, loop.quit)
        run.worker.finished.connect(loop.quit)
        loop.exec()
        QTest.qWait(250)
        self.app.processEvents()

        table = run.table
        self.assertEqual(table.textElideMode(), Qt.TextElideMode.ElideNone)
        needed = table.fontMetrics().horizontalAdvance(long_name)
        self.assertGreaterEqual(
            table.columnWidth(1),
            needed,
            f"名称列 {table.columnWidth(1)}px < 文字 {needed}px，文件名会被截断",
        )

    def test_result_and_copy_pages_have_no_duplicate_title(self) -> None:
        from PyQt6.QtWidgets import QLabel

        for page in (self.window.results_page, self.window.copy_results_tab):
            texts = [
                label.text()
                for label in page.findChildren(QLabel)
                if label.isVisible()
            ]
            self.assertNotIn("搜索结果", texts)
            self.assertNotIn("复制结果", texts)
            self.assertFalse(any("暂无" in text for text in texts))


class TabChromeTests(_Base):
    def test_tab_close_button_has_a_visible_icon(self) -> None:
        """标签页的关闭图标要真的画出来，不能是空白。"""

        from PyQt6.QtWidgets import QTabBar

        (self.root / "a.txt").write_text("a", encoding="utf-8")
        self.window.root_edit.setText(str(self.root))
        self.window.query_edit.setText("txt")
        self.window.start_search()
        key = self.window.results_tabs.current_key()
        run = self.window._runs[key]
        loop = QEventLoop()
        QTimer.singleShot(15000, loop.quit)
        run.worker.finished.connect(loop.quit)
        loop.exec()
        QTest.qWait(250)
        self.app.processEvents()

        tabs = self.window.results_tabs
        tabs.apply_tab_close_buttons()
        self.app.processEvents()
        index = tabs.index_of(key)
        button = tabs.tabBar().tabButton(index, QTabBar.ButtonPosition.RightSide)
        self.assertIsNotNone(button)
        self.assertFalse(button.icon().isNull(), "关闭按钮没有图标")
        # 只保留右侧的一个图标：文字按钮会让标签上出现两个“叉”。
        self.assertEqual(button.text(), "")
        # 左侧不能再有第二个关闭按钮。
        self.assertIsNone(
            tabs.tabBar().tabButton(index, QTabBar.ButtonPosition.LeftSide)
        )

    def test_tab_titles_are_never_elided(self) -> None:
        long_term = "一个很长很长很长很长很长很长的关键字"
        (self.root / "a.txt").write_text("a", encoding="utf-8")
        self.window.root_edit.setText(str(self.root))
        self.window.query_edit.setText(long_term)
        self.window.start_search()
        run = self.window._runs[self.window.results_tabs.current_key()]
        loop = QEventLoop()
        QTimer.singleShot(15000, loop.quit)
        run.worker.finished.connect(loop.quit)
        loop.exec()
        QTest.qWait(250)
        self.app.processEvents()

        tabs = self.window.results_tabs
        self.assertEqual(tabs.elideMode(), Qt.TextElideMode.ElideNone)
        self.assertEqual(tabs.tabBar().elideMode(), Qt.TextElideMode.ElideNone)
        text = tabs.tabText(tabs.index_of(run.key))
        self.assertTrue(text.endswith("0 条") or "条" in text, text)
        self.assertNotIn("…", text)

    def test_no_blank_placeholder_tab_when_task_exists(self) -> None:
        """有结果标签页时，标签栏里不能多出一个空白的占位标签页。"""

        (self.root / "a.txt").write_text("a", encoding="utf-8")
        self.window.root_edit.setText(str(self.root))
        self.window.query_edit.setText("txt")
        self.window.start_search()
        run = self.window._runs[self.window.results_tabs.current_key()]
        loop = QEventLoop()
        QTimer.singleShot(15000, loop.quit)
        run.worker.finished.connect(loop.quit)
        loop.exec()
        QTest.qWait(250)
        self.app.processEvents()

        bar = self.window.results_tabs.tabBar()
        self.assertEqual(bar.count(), 1, "结果出来后又多了一个标签页")
        for index in range(bar.count()):
            self.assertTrue(
                bar.tabText(index).strip(), f"标签 {index} 是空白的"
            )
            self.assertTrue(str(bar.tabData(index) or "").strip())

        # 关掉所有任务后，标签栏收起、标签数归零；空状态不再用透明占位层
        # （它会挡住控件调试的点击），所以这里只检查标签栏与标签数。
        self.window._remove_run(run.key)
        self.app.processEvents()
        self.assertEqual(self.window.results_tabs.count(), 0)
        self.assertFalse(bar.isVisible())
        self.assertFalse(hasattr(self.window, "results_placeholder_label"))

    def test_removing_title_leaves_no_blank_area(self) -> None:
        """去掉“搜索结果”标题后，页面上不应残留一整块空白。"""

        (self.root / "a.txt").write_text("a", encoding="utf-8")
        self.window.root_edit.setText(str(self.root))
        self.window.query_edit.setText("txt")
        self.window.start_search()
        run = self.window._runs[self.window.results_tabs.current_key()]
        loop = QEventLoop()
        QTimer.singleShot(15000, loop.quit)
        run.worker.finished.connect(loop.quit)
        loop.exec()
        QTest.qWait(250)
        self.app.processEvents()

        page = self.window.results_page
        layout = page.scroll_area.widget().layout()
        # 筛选行与统计行之间的空白只能是布局间距（8px），不能再多。
        filter_button = self.window.result_filter_button
        stats_pill = self.window.stat_values["total"].parent()
        gap = (
            stats_pill.mapToGlobal(stats_pill.rect().topLeft()).y()
            - (
                filter_button.mapToGlobal(filter_button.rect().topLeft()).y()
                + filter_button.height()
            )
        )
        self.assertLessEqual(gap, 12, f"筛选行下方残留 {gap}px 空白")
        # 布局里不能有隐藏但占位的控件。
        for index in range(layout.count()):
            item = layout.itemAt(index)
            widget = item.widget() if item is not None else None
            if widget is not None:
                self.assertTrue(
                    widget.isVisible() or widget.height() == 0,
                    f"{widget.objectName()} 隐藏但仍占 {widget.height()}px",
                )


class ScheduledTaskTabTests(_Base):
    def test_scheduled_runs_reuse_the_same_tab(self) -> None:
        """定时任务每次运行都刷新在原来那个结果标签页上，不越开越多。"""

        (self.root / "a.txt").write_text("a", encoding="utf-8")
        task_id = self.window.database.create_scheduled_task(
            SearchOptions(root=str(self.root), term="txt"), interval_minutes=1
        )
        task = self.window.database.get_scheduled_task(task_id)

        def wait(worker) -> None:
            loop = QEventLoop()
            QTimer.singleShot(15000, loop.quit)
            worker.finished.connect(loop.quit)
            loop.exec()
            QTest.qWait(250)
            self.app.processEvents()

        self.window._run_task(task)
        self.app.processEvents()
        first = [run for run in self.window._runs.values() if run.task_id == task_id]
        self.assertEqual(len(first), 1)
        first_run = first[0]
        first_key = first_run.key
        first_page = first_run.page
        wait(first_run.worker)
        self.assertEqual(first_run.model.rowCount(), 1)

        # 第二次运行：结果变多，但标签页仍是同一个。
        (self.root / "b.txt").write_text("b", encoding="utf-8")
        task = self.window.database.get_scheduled_task(task_id)
        self.window._run_task(task)
        self.app.processEvents()
        second = [run for run in self.window._runs.values() if run.task_id == task_id]
        self.assertEqual(len(second), 1, "定时任务开了新的标签页")
        second_run = second[0]
        self.assertEqual(second_run.key, first_key)
        self.assertIs(second_run.page, first_page)
        wait(second_run.worker)
        self.assertEqual(second_run.model.rowCount(), 2)
        # 两次运行都在记录里有记录。
        self.assertGreaterEqual(
            len(self.window.database.list_scheduled_task_runs()), 2
        )
        title = self.window.results_tabs.tabText(
            self.window.results_tabs.index_of(first_key)
        )
        self.assertNotIn("运行中", title)


class MigrationTests(unittest.TestCase):
    def test_old_database_gets_source_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.db"
            connection = sqlite3.connect(path)
            connection.executescript(
                """
                CREATE TABLE searches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    root TEXT NOT NULL, query TEXT NOT NULL,
                    match_mode TEXT NOT NULL, case_sensitive INTEGER NOT NULL,
                    include_hidden INTEGER NOT NULL, started_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL, duration_ms INTEGER NOT NULL,
                    dirs_scanned INTEGER NOT NULL, files_scanned INTEGER NOT NULL,
                    error_count INTEGER NOT NULL, result_count INTEGER NOT NULL,
                    matched_count INTEGER NOT NULL, first_count INTEGER NOT NULL,
                    new_count INTEGER NOT NULL, deleted_count INTEGER NOT NULL,
                    modified_count INTEGER NOT NULL,
                    unchanged_count INTEGER NOT NULL, canceled INTEGER NOT NULL,
                    compared_ids TEXT NOT NULL
                );
                INSERT INTO searches VALUES (
                    1, 'C:/r', 'q', 'contains', 0, 0, 'a', 'b', 1, 0, 0, 0,
                    0, 0, 0, 0, 0, 0, 0, 0, '');
                """
            )
            connection.commit()
            connection.close()

            database = HistoryDatabase(path)
            records = database.list_searches()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].source, "manual")
            self.assertIsNone(records[0].task_id)
            self.assertEqual(database.count_searches("schedule"), 0)
            database.close() if hasattr(database, "close") else None


if __name__ == "__main__":
    unittest.main()
