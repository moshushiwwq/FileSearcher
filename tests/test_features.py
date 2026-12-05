from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEventLoop, QSettings, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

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
    default_data_directory,
    is_writable_directory,
    migrate_legacy_data,
)
from file_searcher.favorites import FavoritesError, FavoritesManager
from file_searcher.main_window import MainWindow


def make_row(path: Path, status: RowStatus = RowStatus.FIRST) -> ResultRow:
    return ResultRow(
        path=str(path),
        name=path.name,
        directory=str(path.parent),
        size=123,
        mtime=456.0,
        status=status,
    )


class FolderSearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "ReportFolder").mkdir()
        (self.root / "ReportFolder" / "inside.txt").write_text("x", encoding="utf-8")
        (self.root / "Other").mkdir()
        (self.root / "Other" / "report.txt").write_text("y", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_folders_can_match_the_query(self) -> None:
        options = SearchOptions(
            root=str(self.root), term="report", include_folders=True
        )
        entries = list(scan_files(options, QueryMatcher(options), lambda: False))
        folders = [entry for entry in entries if entry.is_dir]
        files = [entry for entry in entries if not entry.is_dir]
        self.assertEqual([entry.name for entry in folders], ["ReportFolder"])
        self.assertEqual([entry.name for entry in files], ["report.txt"])

    def test_progress_is_reported_during_scan(self) -> None:
        options = SearchOptions(root=str(self.root), term=".txt")
        snapshots: list[ScanStats] = []
        list(
            scan_files(
                options,
                QueryMatcher(options),
                lambda: False,
                progress_cb=snapshots.append,
                progress_interval=0.0,
            )
        )
        self.assertTrue(snapshots)
        self.assertGreaterEqual(snapshots[-1].files_scanned, 2)


class MergeAndMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.db = HistoryDatabase(self.base / "history.db")
        self.root = self.base / "root"
        self.root.mkdir()
        self.a = self.root / "a.txt"
        self.b = self.root / "b.txt"
        self.a.write_text("a", encoding="utf-8")
        self.b.write_text("b", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _save(self, rows, *, merge_into=None, root=None, term=".txt") -> int:
        options = SearchOptions(root=str(root or self.root), term=term)
        return self.db.save_search(
            options=options,
            started_at="2026-01-01T10:00:00+08:00",
            finished_at="2026-01-01T10:00:01+08:00",
            duration_ms=100,
            stats=ScanStats(dirs_scanned=1, files_scanned=2, matched=len(rows)),
            rows=rows,
            compared_ids=(),
            canceled=False,
            merge_into=merge_into,
        )

    def test_merge_keeps_one_record_and_updates_it(self) -> None:
        options = SearchOptions(root=str(self.root), term=".txt")
        first_id = self._save([make_row(self.a)])
        self.assertEqual(self.db.find_merge_target(options), first_id)

        merged_id = self._save([make_row(self.b)], merge_into=first_id)
        self.assertEqual(merged_id, first_id)
        self.assertEqual(self.db.count_searches(), 1)
        record = self.db.list_searches()[0]
        self.assertEqual(record.run_count, 2)
        loaded = self.db.get_search(first_id)
        self.assertIsNotNone(loaded)
        self.assertEqual([row.name for row in loaded[1]], ["b.txt"])

    def test_merge_target_requires_exact_root(self) -> None:
        sub = self.root / "sub"
        sub.mkdir()
        options = SearchOptions(root=str(self.root), term=".txt")
        self._save([make_row(self.a)])
        self.assertIsNone(
            self.db.find_merge_target(SearchOptions(root=str(sub), term=".txt"))
        )
        self.assertIsNone(self.db.find_merge_target(options.__class__(
            root=str(self.root), term=".txt", include_folders=True
        )))

    def test_old_database_is_migrated(self) -> None:
        old_path = self.base / "old.db"
        connection = sqlite3.connect(old_path)
        try:
            connection.executescript(
                """
                CREATE TABLE searches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, root TEXT NOT NULL,
                    query TEXT NOT NULL, match_mode TEXT NOT NULL,
                    case_sensitive INTEGER NOT NULL, include_hidden INTEGER NOT NULL,
                    started_at TEXT NOT NULL, finished_at TEXT NOT NULL,
                    duration_ms INTEGER NOT NULL, dirs_scanned INTEGER NOT NULL,
                    files_scanned INTEGER NOT NULL, error_count INTEGER NOT NULL,
                    result_count INTEGER NOT NULL, matched_count INTEGER NOT NULL,
                    first_count INTEGER NOT NULL, new_count INTEGER NOT NULL,
                    deleted_count INTEGER NOT NULL, modified_count INTEGER NOT NULL,
                    unchanged_count INTEGER NOT NULL, canceled INTEGER NOT NULL,
                    compared_ids TEXT NOT NULL
                );
                CREATE TABLE results (
                    search_id INTEGER NOT NULL, position INTEGER NOT NULL,
                    path TEXT NOT NULL, name TEXT NOT NULL, directory TEXT NOT NULL,
                    size INTEGER NOT NULL, mtime REAL NOT NULL, status TEXT NOT NULL,
                    present INTEGER NOT NULL, PRIMARY KEY (search_id, path)
                ) WITHOUT ROWID;
                INSERT INTO searches VALUES (
                    1, 'D:/x', '.txt', 'contains', 0, 0,
                    '2025-01-01T00:00:00+08:00', '2025-01-01T00:00:01+08:00',
                    100, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, ''
                );
                """
            )
            connection.commit()
        finally:
            connection.close()

        migrated = HistoryDatabase(old_path)
        records = migrated.list_searches()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].run_count, 1)
        self.assertFalse(records[0].include_folders)

        options = SearchOptions(root=str(self.root), term=".txt", include_folders=True)
        migrated.save_search(
            options=options,
            started_at="2026-01-01T10:00:00+08:00",
            finished_at="2026-01-01T10:00:01+08:00",
            duration_ms=100,
            stats=ScanStats(),
            rows=[make_row(self.a)],
            compared_ids=(),
            canceled=False,
        )
        self.assertEqual(migrated.count_searches(), 2)


class FavoritesManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.db = HistoryDatabase(self.base / "history.db")
        self.root = self.base / "favorites"
        self.manager = FavoritesManager(self.db, self.root)
        self.source = self.base / "source"
        self.source.mkdir()
        self.file_a = self.source / "a.txt"
        self.file_a.write_text("hello", encoding="utf-8")
        self.file_b = self.source / "b.txt"
        self.file_b.write_text("world", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_default_folder_and_copy(self) -> None:
        folder = self.manager.ensure_default_folder()
        self.assertEqual(folder.name, "默认收藏")
        added, skipped, errors = self.manager.add_files(
            folder, [str(self.file_a), str(self.file_a)]
        )
        self.assertEqual(len(added), 1)
        self.assertEqual(len(skipped), 1)
        self.assertEqual(errors, [])
        copied = self.manager.file_path(added[0])
        self.assertTrue(copied.is_file())
        self.assertEqual(copied.read_text(encoding="utf-8"), "hello")
        # Original stays untouched.
        self.assertTrue(self.file_a.is_file())

    def test_rename_folder_moves_files(self) -> None:
        folder = self.manager.create_folder("文档")
        added, _skipped, _errors = self.manager.add_files(folder, [str(self.file_a)])
        copied = self.manager.file_path(added[0])
        self.manager.rename_folder(folder, "资料")
        fresh = self.manager.database.get_favorite_folder(folder.id)
        self.assertIsNotNone(fresh)
        self.assertEqual(fresh.name, "资料")
        self.assertTrue(added[0].filename)
        self.assertTrue((self.root / "资料" / added[0].filename).is_file())
        self.assertFalse(copied.exists())

    def test_change_root_moves_everything(self) -> None:
        folder = self.manager.create_folder("归档")
        added, _skipped, _errors = self.manager.add_files(folder, [str(self.file_b)])
        new_root = self.base / "new-favorites"
        self.manager.change_root(new_root)
        self.assertEqual(self.manager.root, new_root.resolve())
        self.assertTrue(
            (new_root / "归档" / added[0].filename).is_file()
        )
        self.assertFalse((self.root / "归档").exists())
        # Original files are untouched.
        self.assertTrue(self.file_b.is_file())

    def test_nested_root_is_rejected(self) -> None:
        self.manager.ensure_default_folder()
        with self.assertRaises(FavoritesError):
            self.manager.change_root(self.root / "inside")

    def test_remove_file_deletes_copy_only(self) -> None:
        folder = self.manager.ensure_default_folder()
        added, _skipped, _errors = self.manager.add_files(folder, [str(self.file_a)])
        copied = self.manager.file_path(added[0])
        self.manager.remove_file(added[0])
        self.assertFalse(copied.exists())
        self.assertTrue(self.file_a.is_file())
        self.assertEqual(self.manager.database.list_favorite_files(), [])


class TabbedUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "tree"
        (self.root / "docs" / "reports").mkdir(parents=True)
        (self.root / "docs" / "note.txt").write_text("a", encoding="utf-8")
        (self.root / "docs" / "reports" / "report.txt").write_text(
            "b", encoding="utf-8"
        )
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
        if self.window.worker is not None:
            self.window.worker.stop()
            self.window.worker.wait(5000)
        self.window.close()
        self.app.processEvents()
        self.tmp.cleanup()

    def _search(self, term: str = "report", include_folders: bool = False) -> None:
        self.window.root_edit.setText(str(self.root))
        self.window.query_edit.setText(term)
        self.window.folders_checkbox.setChecked(include_folders)
        self.window.start_search()
        worker = self.window.worker
        self.assertIsNotNone(worker)
        loop = QEventLoop()
        timeout = QTimer()
        timeout.setSingleShot(True)
        timeout.timeout.connect(loop.quit)
        timeout.start(15000)
        worker.finished.connect(loop.quit)
        loop.exec()
        QTest.qWait(200)
        self.app.processEvents()

    def test_tabs_exist_and_are_movable(self) -> None:
        # 标签页精简为 5 个：搜索 / 复制 / 记录 / 定时任务 / 收藏夹。
        self.assertEqual(self.window.tabs.count(), 5)
        labels = [self.window.tabs.tabText(i) for i in range(5)]
        self.assertEqual(
            labels,
            ["搜索", "复制", "记录", "定时任务", "收藏夹"],
        )
        self.assertTrue(self.window.tabs.isMovable())

    def test_folder_rows_and_folder_filter(self) -> None:
        self._search("report", include_folders=True)
        model = self.window.results_model
        names = [model.row_at(i).name for i in range(model.rowCount())]
        self.assertIn("reports", names)
        folder_row = next(
            model.row_at(i) for i in range(model.rowCount())
            if model.row_at(i).name == "reports"
        )
        self.assertTrue(folder_row.is_dir)

        self.window.folder_filter_edit.setText("reports")
        self.app.processEvents()
        self.window._apply_result_filters()
        visible_names = {
            model.row_at(i).name for i in range(model.rowCount())
        }
        self.assertIn("reports", visible_names)
        self.assertIn("report.txt", visible_names)
        self.assertNotIn("note.txt", visible_names)

    def test_hierarchy_text_is_relative(self) -> None:
        self._search("report", include_folders=False)
        # 层级显示现在在“筛选”按钮的弹层里，对所有任务标签页生效。
        self.window.hierarchy_checkbox.setChecked(True)
        self.window._on_hierarchy_toggled(True)
        self.window._apply_result_filters()
        self.app.processEvents()
        model = self.window.results_model
        self.assertTrue(model._hierarchy)
        self.assertEqual(model._search_root, str(self.root))
        texts = [
            model.data(model.index(i, 3)) for i in range(model.rowCount())
        ]
        directories = [
            model.row_at(i).directory for i in range(model.rowCount())
        ]
        # 层级模式下目录按相对路径显示。
        self.assertTrue(
            any(
                text != directory and "reports" in text
                for text, directory in zip(texts, directories)
            ),
            tuple(zip(texts, directories)),
        )

    def test_favorites_tab_lists_copied_files(self) -> None:
        manager = self.window.favorites
        self.assertIsNotNone(manager)
        folder = manager.ensure_default_folder()
        manager.add_files(folder, [str(self.root / "docs" / "note.txt")])
        self.window._refresh_favorites_folders()
        self.app.processEvents()
        self.assertEqual(self.window.favorite_files_table.rowCount(), 1)
        item = self.window.favorite_files_table.item(0, 0)
        self.assertEqual(item.text(), "note.txt")

    def test_settings_survive_restart(self) -> None:
        self.window.close_to_tray_checkbox.setChecked(True)
        self.window.merge_history_checkbox.setChecked(True)
        self.window.folders_checkbox.setChecked(True)
        self.window.hierarchy_checkbox.setChecked(True)
        self.window._save_settings()
        self.window.close()
        self.app.processEvents()
        self.settings.sync()

        reopened = MainWindow(
            database_path=self.base / "history.db",
            settings=self.settings,
            favorites_root=self.base / "favorites",
        )
        reopened.show()
        self.app.processEvents()
        self.assertTrue(reopened.close_to_tray_checkbox.isChecked())
        self.assertTrue(reopened.merge_history_checkbox.isChecked())
        self.assertTrue(reopened.folders_checkbox.isChecked())
        self.assertTrue(reopened.hierarchy_checkbox.isChecked())
        self.assertEqual(reopened.results_model._hierarchy, True)
        reopened.close()
        self.app.processEvents()
        self.window = reopened


class DataDirectoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_environment_override_wins(self) -> None:
        target = self.base / "custom-data"
        with mock.patch.dict(
            os.environ, {"FILE_SEARCHER_DATA_DIR": str(target)}, clear=False
        ):
            self.assertEqual(default_data_directory(), target)

    def test_writable_check_rejects_a_file(self) -> None:
        target = self.base / "not-a-directory"
        target.write_text("x", encoding="utf-8")
        self.assertFalse(is_writable_directory(target))

    def test_legacy_data_is_copied(self) -> None:
        source = self.base / "source"
        target = self.base / "target"
        source.mkdir()
        HistoryDatabase(source / "history.db")
        (source / "Favorites" / "默认收藏").mkdir(parents=True)
        (source / "Favorites" / "默认收藏" / "note.txt").write_text(
            "favorite", encoding="utf-8"
        )

        migrate_legacy_data(target, source_directory=source)

        self.assertTrue((target / "history.db").is_file())
        self.assertTrue((target / "Favorites" / "默认收藏" / "note.txt").is_file())

    def test_corrupt_database_is_quarantined(self) -> None:
        path = self.base / "history.db"
        path.write_bytes(b"this is not a sqlite database" * 100)

        database = HistoryDatabase(path)

        self.assertTrue(path.is_file())
        self.assertEqual(database.list_searches(limit=10), [])
        quarantined = list(self.base.glob("history.db.corrupt-*"))
        self.assertTrue(quarantined)


class SplashAndAutostartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_splash_can_play_and_finish(self) -> None:
        from file_searcher.splash import LaunchSplash

        splash = LaunchSplash()
        splash.play()
        QTest.qWait(120)
        self.assertTrue(splash.isVisible())
        splash.finish()
        QTest.qWait(600)
        self.assertFalse(splash.isVisible())
        splash.deleteLater()

    def test_launch_command_contains_autostart_flag(self) -> None:
        from file_searcher import autostart

        command = autostart._launch_command()
        self.assertIn("--autostart", command)
        self.assertTrue(command.startswith('"'))

    def test_frozen_launch_command_sets_working_directory(self) -> None:
        from file_searcher import autostart

        executable = Path(tempfile.gettempdir()) / "FileSearcherTest" / "FileSearcher.exe"
        with mock.patch.object(autostart.sys, "frozen", True, create=True), mock.patch.object(
            autostart.sys, "executable", str(executable)
        ):
            command = autostart._launch_command()

        self.assertIn("cmd.exe /c start", command)
        self.assertIn(f'/d "{executable.parent}"', command)
        self.assertEqual(autostart._command_program(command), str(executable))


if __name__ == "__main__":
    unittest.main()
