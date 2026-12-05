from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEventLoop, QSettings, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QAbstractItemView, QApplication

from file_searcher.core import (
    QueryMatcher,
    ResultRow,
    RowStatus,
    ScanStats,
    SearchOptions,
    scan_files,
)
from file_searcher.database import (
    HistoryDatabase,
    data_directory_candidates,
    default_data_directory,
)
from file_searcher.main_window import MainWindow, PlainPage, ScrollPage


def row_for(path: Path, status: RowStatus = RowStatus.FIRST) -> ResultRow:
    return ResultRow(
        path=str(path),
        name=path.name,
        directory=str(path.parent),
        size=10,
        mtime=10.0,
        status=status,
    )


class FolderOnlyScanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "ReportFolder").mkdir()
        (self.root / "ReportFolder" / "child").mkdir()
        (self.root / "ReportFolder" / "file.txt").write_text("x", encoding="utf-8")
        (self.root / "report-file.txt").write_text("y", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_folders_only_returns_folders_and_skips_files(self) -> None:
        options = SearchOptions(
            root=str(self.root), term="report", folders_only=True
        )
        entries = list(scan_files(options, QueryMatcher(options), lambda: False))
        self.assertTrue(entries)
        self.assertTrue(all(entry.is_dir for entry in entries))
        self.assertEqual(
            sorted(entry.name for entry in entries),
            ["ReportFolder"],
        )

    def test_folders_only_implies_include_folders(self) -> None:
        options = SearchOptions(root=str(self.root), term="report", folders_only=True)
        self.assertTrue(options.include_folders)


class HistoryGroupingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.file = self.root / "note.txt"
        self.file.write_text("x", encoding="utf-8")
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
        self.window._really_quit = True
        self.window.close()
        self.app.processEvents()
        self.tmp.cleanup()

    def _save_run(self, *, new: int = 0, deleted: int = 0, modified: int = 0) -> int:
        options = SearchOptions(root=str(self.root), term="txt")
        return self.window.database.save_search(
            options=options,
            started_at="2026-01-01T10:00:00+08:00",
            finished_at="2026-01-01T10:00:01+08:00",
            duration_ms=100,
            stats=ScanStats(dirs_scanned=1, files_scanned=1, matched=1),
            rows=[row_for(self.file)],
            compared_ids=(),
            canceled=False,
        )

    def test_same_search_is_one_folder_group(self) -> None:
        for _ in range(3):
            self._save_run()
        self.window._refresh_history()
        self.assertEqual(len(self.window._history_groups), 1)
        group = self.window._history_groups[0]
        self.assertEqual(group.count, 3)
        tree = self.window.history_tree
        self.assertEqual(tree.topLevelItemCount(), 1)
        top = tree.topLevelItem(0)
        # 分组下挂每次运行；默认折叠，可单独展开。
        self.assertEqual(top.childCount(), 3)
        self.assertFalse(top.isExpanded())
        tree.expandItem(top)
        self.app.processEvents()
        self.assertTrue(top.isExpanded())

        # 右侧表格只显示当前分组下的运行记录
        self.assertEqual(self.window.history_runs_table.rowCount(), 3)

    def test_deleting_group_removes_all_runs(self) -> None:
        for _ in range(3):
            self._save_run()
        self.window._refresh_history()
        self.window.history_list.setCurrentRow(0)
        self.window._confirm = lambda *args, **kwargs: True
        self.window._delete_selected_history()
        self.app.processEvents()
        self.assertEqual(self.window.database.count_searches(), 0)
        self.assertEqual(self.window.history_list.count(), 0)


class ScheduledSearchTests(unittest.TestCase):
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
        self.window.root_edit.setText(str(self.root))
        self.window.query_edit.setText("txt")

    def tearDown(self) -> None:
        for worker in (self.window.worker, self.window._task_worker):
            if worker is not None:
                worker.stop()
                worker.wait(5000)
        self.window._really_quit = True
        self.window.close()
        self.app.processEvents()
        self.tmp.cleanup()

    def _search(self) -> None:
        self.window.start_search()
        worker = self.window.worker
        self.assertIsNotNone(worker)
        loop = QEventLoop()
        worker.finished.connect(loop.quit)
        QTimer.singleShot(15000, loop.quit)
        loop.exec()
        QTest.qWait(150)
        self.app.processEvents()

    def test_scheduled_search_notifies_about_changes(self) -> None:
        (self.root / "first.txt").write_text("a", encoding="utf-8")
        self._search()
        self.assertEqual(self.window.database.count_searches(), 1)
        record = self.window.database.list_searches()[0]

        self.window.database.create_scheduled_task(
            SearchOptions(root=str(self.root), term="txt"),
            interval_minutes=1,
            source_search_id=record.id,
        )
        self.window._refresh_scheduled_tasks()
        task = self.window.database.list_scheduled_tasks()[0]

        (self.root / "second.txt").write_text("b", encoding="utf-8")
        self.window._run_task(task)
        worker = self.window._task_worker
        self.assertIsNotNone(worker)
        loop = QEventLoop()
        worker.finished.connect(loop.quit)
        QTimer.singleShot(15000, loop.quit)
        loop.exec()
        QTest.qWait(150)
        self.app.processEvents()

        # 定时任务每次执行都写入独立的 source=schedule 快照，不合并手动记录。
        self.assertEqual(self.window.database.count_searches(), 2)
        self.assertEqual(self.window.database.count_searches("manual"), 1)
        self.assertEqual(self.window.database.count_searches("schedule"), 1)
        self.assertIn("发现", self.window.schedule_status_label.text())
        self.assertTrue(self.window.notice_bar.isVisible())
        self.assertEqual(len(self.window._history_groups), 1)
        self.assertEqual(self.window._history_groups[0].count, 2)
        loaded = self.window.database.get_search(record.id)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded[0].result_count, 1)
        snapshot = self.window.database.list_searches(source="schedule")[0]
        self.assertEqual(snapshot.result_count, 2)
        self.assertEqual(snapshot.new_count, 1)
        self.assertEqual(snapshot.task_id, task.id)
        updated = self.window.database.get_scheduled_task(task.id)
        self.assertIsNotNone(updated)
        self.assertEqual(updated.last_change_count, 1)
        self.assertEqual(updated.last_record_id, snapshot.id)
        self.assertEqual(updated.source_search_id, snapshot.id)

        runs = self.window.database.list_scheduled_task_runs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].record_id, snapshot.id)
        self.assertEqual(runs[0].snapshot_id, snapshot.id)
        self.assertEqual(runs[0].change_count, 1)
        self.assertEqual(self.window.schedule_runs_list.rowCount(), 1)


class LayoutAndHelpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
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
        self.window._really_quit = True
        self.window.close()
        self.app.processEvents()
        self.tmp.cleanup()

    def test_settings_page_scrolls_and_window_is_resizable(self) -> None:
        # 搜索页现在是“搜索参数 / 搜索结果”两个子页，参数子页本身可滚动。
        self.assertIsInstance(self.window.settings_tab, PlainPage)
        self.assertIsInstance(self.window.search_params_page, ScrollPage)
        self.assertIs(
            self.window.search_params_page.layout.itemAt(0).widget(),
            self.window.search_card,
        )
        self.assertLessEqual(self.window.minimumWidth(), 900)
        self.assertLessEqual(self.window.minimumHeight(), 600)
        self.assertEqual(
            self.window.history_list.verticalScrollMode(),
            QAbstractItemView.ScrollMode.ScrollPerPixel,
        )
        self.assertEqual(
            self.window.results_table.verticalScrollMode(),
            QAbstractItemView.ScrollMode.ScrollPerPixel,
        )

    def test_behaviour_switches_live_in_help_dialog(self) -> None:
        dialog = self.window.help_dialog
        self.assertEqual(dialog.stack.count(), 5)
        self.assertTrue(dialog.isAncestorOf(self.window.merge_history_checkbox))
        self.assertTrue(dialog.isAncestorOf(self.window.close_to_tray_checkbox))
        self.assertTrue(dialog.isAncestorOf(self.window.autostart_checkbox))
        # They must not be inside the search settings page.
        self.assertFalse(self.window.settings_tab.isAncestorOf(self.window.close_to_tray_checkbox))

    def test_compact_stat_pills_exist(self) -> None:
        for key in ("total", "new", "deleted", "modified", "unchanged", "first"):
            self.assertIn(key, self.window.stat_values)
        self.assertEqual(self.window.stat_values["total"].text(), "0")


class SystemDriveDataTests(unittest.TestCase):
    def test_candidates_stay_on_the_system_drive(self) -> None:
        candidates = data_directory_candidates()
        self.assertTrue(candidates)
        for candidate in candidates:
            self.assertEqual(candidate.drive.upper(), "C:")

    def test_default_directory_is_not_next_to_the_executable(self) -> None:
        executable = Path(tempfile.gettempdir()) / "FileSearcherTest" / "FileSearcher.exe"
        with mock.patch("file_searcher.database.sys.frozen", True, create=True), mock.patch(
            "file_searcher.database.sys.executable", str(executable)
        ):
            directory = default_data_directory()
        self.assertNotEqual(directory, executable.parent / "data")
        self.assertEqual(directory.drive.upper(), "C:")


class FolderOnlyDatabaseTests(unittest.TestCase):
    def test_exact_baseline_uses_only_the_linked_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "root"
            root.mkdir()
            first = root / "first.txt"
            second = root / "second.txt"
            first.write_text("a", encoding="utf-8")
            second.write_text("b", encoding="utf-8")
            database = HistoryDatabase(base / "history.db")
            options = SearchOptions(root=str(root), term="txt")
            first_id = database.save_search(
                options=options,
                started_at="2026-01-01T10:00:00+08:00",
                finished_at="2026-01-01T10:00:01+08:00",
                duration_ms=10,
                stats=ScanStats(),
                rows=[row_for(first)],
                compared_ids=(),
                canceled=False,
            )
            database.save_search(
                options=options,
                started_at="2026-01-02T10:00:00+08:00",
                finished_at="2026-01-02T10:00:01+08:00",
                duration_ms=10,
                stats=ScanStats(),
                rows=[row_for(second)],
                compared_ids=(),
                canceled=False,
            )

            ordinary = database.find_baselines(options)
            self.assertEqual({item.name for item in ordinary.files.values()}, {"second.txt"})

            exact = database.find_baselines(options, baseline_search_id=first_id)
            self.assertEqual([record.id for record in exact.records], [first_id])
            self.assertEqual({item.name for item in exact.files.values()}, {"first.txt"})

    def test_folders_only_records_do_not_share_baselines_with_all_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "root"
            root.mkdir()
            folder = root / "reports"
            folder.mkdir()
            database = HistoryDatabase(base / "history.db")
            folder_options = SearchOptions(
                root=str(root), term="report", folders_only=True
            )
            database.save_search(
                options=folder_options,
                started_at="2026-01-01T10:00:00+08:00",
                finished_at="2026-01-01T10:00:01+08:00",
                duration_ms=10,
                stats=ScanStats(),
                rows=[ResultRow(
                    path=str(folder), name=folder.name, directory=str(root),
                    size=0, mtime=1.0, status=RowStatus.FIRST, is_dir=True,
                )],
                compared_ids=(),
                canceled=False,
            )
            all_options = SearchOptions(root=str(root), term="report", include_folders=True)
            self.assertEqual(database.find_baselines(all_options).records, [])
            records = database.list_searches()
            self.assertTrue(records[0].folders_only)


if __name__ == "__main__":
    unittest.main()
