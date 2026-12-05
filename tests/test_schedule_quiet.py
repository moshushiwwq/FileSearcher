from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QDateTime, QEventLoop, QSettings, QTime, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from file_searcher.core import (
    QueryMatcher,
    ResultRow,
    RowStatus,
    ScanStats,
    SearchOptions,
    minute_in_quiet_period,
    normalize_query,
)
from file_searcher.database import HistoryDatabase
from file_searcher.main_window import MainWindow, ScheduledTaskDialog


def row_for(path: Path) -> ResultRow:
    stat = path.stat()
    return ResultRow(
        path=str(path),
        name=path.name,
        directory=str(path.parent),
        size=stat.st_size,
        mtime=stat.st_mtime,
        status=RowStatus.FIRST,
    )


class MultiKeywordTests(unittest.TestCase):
    def test_contains_mode_matches_any_keyword(self) -> None:
        options = SearchOptions(root="C:\\", term="报告|invoice")
        matcher = QueryMatcher(options)
        self.assertEqual(options.term, "报告 | invoice")
        self.assertTrue(matcher.matches("年度报告.docx"))
        self.assertTrue(matcher.matches("INVOICE-2026.pdf"))
        self.assertFalse(matcher.matches("notes.txt"))

    def test_wildcard_mode_uses_all_keywords(self) -> None:
        options = SearchOptions(
            root="C:\\", term="*.jpg|*.png", match_mode="wildcard"
        )
        matcher = QueryMatcher(options)
        self.assertTrue(matcher.matches("photo.JPG"))
        self.assertTrue(matcher.matches("icon.png"))
        self.assertFalse(matcher.matches("readme.md"))

    def test_regex_pipe_keeps_alternation_meaning(self) -> None:
        options = SearchOptions(root="C:\\", term="^a|^b", match_mode="regex")
        self.assertEqual(normalize_query(options.term, "regex"), "^a|^b")
        matcher = QueryMatcher(options)
        self.assertTrue(matcher.matches("alpha.txt"))
        self.assertTrue(matcher.matches("beta.txt"))
        self.assertFalse(matcher.matches("gamma.txt"))

    def test_multiple_regexes_are_one_per_line(self) -> None:
        options = SearchOptions(
            root="C:\\", term=r"\.txt$" + "\n" + r"\.md$", match_mode="regex"
        )
        matcher = QueryMatcher(options)
        self.assertTrue(matcher.matches("a.txt"))
        self.assertTrue(matcher.matches("b.md"))
        self.assertFalse(matcher.matches("c.doc"))


class QuietTimeTests(unittest.TestCase):
    def test_overnight_period(self) -> None:
        start, end = 22 * 60, 8 * 60
        self.assertTrue(minute_in_quiet_period(start, end, 23 * 60))
        self.assertTrue(minute_in_quiet_period(start, end, 7 * 60))
        self.assertFalse(minute_in_quiet_period(start, end, 12 * 60))

    def test_end_minute_is_exclusive(self) -> None:
        self.assertTrue(minute_in_quiet_period(9 * 60, 18 * 60, 9 * 60))
        self.assertFalse(minute_in_quiet_period(9 * 60, 18 * 60, 18 * 60))

    def test_equal_endpoints_mean_all_day(self) -> None:
        self.assertTrue(minute_in_quiet_period(0, 0, 13 * 60))

    def test_database_keeps_multiple_periods(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = HistoryDatabase(Path(directory) / "history.db")
            first = database.add_quiet_period(8 * 60, 12 * 60)
            second = database.add_quiet_period(22 * 60, 7 * 60)
            periods = database.list_quiet_periods()
            self.assertEqual([period.id for period in periods], [first, second])
            database.set_quiet_period_enabled(first, False)
            periods = database.list_quiet_periods()
            self.assertFalse(periods[0].enabled)
            database.delete_quiet_period(second)
            self.assertEqual(len(database.list_quiet_periods()), 1)


class ScheduledTaskDefinitionTests(unittest.TestCase):
    def test_old_database_gets_start_time_column_and_quiet_table(self) -> None:
        import sqlite3

        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "history.db"
            connection = sqlite3.connect(db_path)
            try:
                connection.execute(
                    """
                    CREATE TABLE scheduled_tasks (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        source_search_id INTEGER,
                        root TEXT NOT NULL,
                        query TEXT NOT NULL,
                        match_mode TEXT NOT NULL,
                        case_sensitive INTEGER NOT NULL,
                        include_hidden INTEGER NOT NULL,
                        include_folders INTEGER NOT NULL,
                        folders_only INTEGER NOT NULL DEFAULT 0,
                        interval_minutes INTEGER NOT NULL,
                        enabled INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL,
                        last_run_at TEXT NOT NULL DEFAULT '',
                        last_status TEXT NOT NULL DEFAULT '',
                        last_change_count INTEGER NOT NULL DEFAULT 0,
                        last_record_id INTEGER
                    )
                    """
                )
                connection.commit()
            finally:
                connection.close()
            database = HistoryDatabase(db_path)
            connection = database._connect()
            try:
                columns = {
                    row[1]
                    for row in connection.execute(
                        "PRAGMA table_info(scheduled_tasks)"
                    ).fetchall()
                }
            finally:
                connection.close()
            self.assertIn("start_at", columns)
            self.assertEqual(database.list_quiet_periods(), [])

    def test_start_time_and_multiple_keywords_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = HistoryDatabase(Path(directory) / "history.db")
            start_at = (datetime.now().astimezone() + timedelta(days=2)).isoformat(
                timespec="seconds"
            )
            task_id = database.create_scheduled_task(
                SearchOptions(
                    root=directory, term="*.txt|*.md", match_mode="wildcard"
                ),
                interval_minutes=5,
                start_at=start_at,
            )
            task = database.get_scheduled_task(task_id)
            self.assertIsNotNone(task)
            self.assertEqual(task.start_at, start_at)
            self.assertEqual(task.query, "*.txt | *.md")
            self.assertEqual(task.interval_minutes, 5)

            database.update_scheduled_task(
                task_id,
                SearchOptions(root=directory, term="报告|账单"),
                interval_minutes=15,
                start_at="",
                enabled=False,
            )
            updated = database.get_scheduled_task(task_id)
            self.assertEqual(updated.query, "报告 | 账单")
            self.assertEqual(updated.interval_minutes, 15)
            self.assertEqual(updated.start_at, "")
            self.assertFalse(updated.enabled)


class ScheduledUiTests(unittest.TestCase):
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

    def _save_record(self) -> int:
        file_path = self.root / "first.txt"
        file_path.write_text("a", encoding="utf-8")
        return self.window.database.save_search(
            options=SearchOptions(root=str(self.root), term="txt"),
            started_at="2026-01-01T10:00:00+08:00",
            finished_at="2026-01-01T10:00:01+08:00",
            duration_ms=10,
            stats=ScanStats(),
            rows=[row_for(file_path)],
            compared_ids=(),
            canceled=False,
        )

    def _run_task_blocking(self, task_id: int) -> None:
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

    def test_quiet_period_can_be_added_and_deleted(self) -> None:
        self.window._refresh_quiet_periods()
        self.window.quiet_start_edit.setTime(QTime(23, 0))
        self.window.quiet_end_edit.setTime(QTime(6, 30))
        self.window._on_add_quiet_period()
        self.assertEqual(self.window.quiet_table.rowCount(), 1)
        self.assertEqual(len(self.window.database.list_quiet_periods()), 1)
        self.window.quiet_table.selectRow(0)
        self.window._confirm = lambda *args, **kwargs: True
        self.window._on_delete_quiet_period()
        self.assertEqual(self.window.quiet_table.rowCount(), 0)
        self.assertEqual(self.window.database.list_quiet_periods(), [])

    def test_multikeyword_task_creates_then_merges_one_record(self) -> None:
        (self.root / "a.txt").write_text("a", encoding="utf-8")
        (self.root / "b.md").write_text("b", encoding="utf-8")
        (self.root / "c.bin").write_text("c", encoding="utf-8")
        task_id = self.window.database.create_scheduled_task(
            SearchOptions(
                root=str(self.root), term="*.txt|*.md", match_mode="wildcard"
            ),
            interval_minutes=1,
        )
        self._run_task_blocking(task_id)
        records = self.window.database.list_searches()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].query, "*.txt | *.md")
        self.assertEqual(records[0].result_count, 2)
        self.assertEqual(records[0].source, "schedule")
        self.assertEqual(records[0].task_id, task_id)
        first_id = records[0].id

        (self.root / "d.md").write_text("d", encoding="utf-8")
        self._run_task_blocking(task_id)
        # 每次执行都是独立快照：不合并、不覆盖，且仍与“定时任务记录”共用同一份。
        records = self.window.database.list_searches()
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].result_count, 3)
        self.assertEqual(records[0].new_count, 1)
        self.assertNotEqual(records[0].id, first_id)
        self.assertEqual(records[1].id, first_id)
        self.assertEqual(self.window._history_groups[0].count, 2)
        runs = self.window.database.list_scheduled_task_runs()
        self.assertEqual(len(runs), 2)
        self.assertEqual(
            {run.snapshot_id for run in runs},
            {records[0].id, records[1].id},
        )

    def test_future_start_blocks_the_task(self) -> None:
        record_id = self._save_record()
        start_at = (datetime.now().astimezone() + timedelta(days=1)).isoformat(
            timespec="seconds"
        )
        task_id = self.window.database.create_scheduled_task(
            SearchOptions(root=str(self.root), term="txt"),
            interval_minutes=1,
            source_search_id=record_id,
            start_at=start_at,
        )
        task = self.window.database.get_scheduled_task(task_id)
        self.assertFalse(self.window._task_due(task))

        self.window.database.set_scheduled_task_start_at(task_id, "")
        self.window.database.mark_scheduled_task_run(
            task_id,
            run_at=(
                datetime.now().astimezone() - timedelta(hours=2)
            ).isoformat(timespec="seconds"),
            status="已运行",
            change_count=0,
            record_id=None,
        )
        task = self.window.database.get_scheduled_task(task_id)
        self.assertTrue(self.window._task_due(task))

    def test_quiet_period_suppresses_the_notice_bar(self) -> None:
        record_id = self._save_record()
        task_id = self.window.database.create_scheduled_task(
            SearchOptions(root=str(self.root), term="txt"),
            interval_minutes=1,
            source_search_id=record_id,
        )
        self.window.database.add_quiet_period(0, 23 * 60 + 59)
        self.window._refresh_quiet_periods()
        self.assertTrue(self.window._is_quiet_now())

        (self.root / "second.txt").write_text("b", encoding="utf-8")
        task = self.window.database.get_scheduled_task(task_id)
        self.window._run_task(task)
        worker = self.window._task_worker
        self.assertIsNotNone(worker)
        loop = QEventLoop()
        worker.finished.connect(loop.quit)
        QTimer.singleShot(15000, loop.quit)
        loop.exec()
        QTest.qWait(150)
        self.app.processEvents()

        self.assertFalse(self.window.notice_bar.isVisible())
        self.assertIn("免打扰", self.window.schedule_status_label.text())
        runs = self.window.database.list_scheduled_task_runs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].change_count, 1)

    def test_task_dialog_collects_multiple_keywords_and_start_time(self) -> None:
        dialog = ScheduledTaskDialog(self.window)
        dialog.root_edit.setText(str(self.root))
        dialog.keywords_edit.setPlainText("*.txt\n*.md")
        dialog.mode_combo.setCurrentIndex(
            dialog.mode_combo.findData("wildcard")
        )
        dialog.interval_spin.setValue(12)
        dialog.start_checkbox.setChecked(True)
        dialog.start_edit.setDateTime(QDateTime.currentDateTime().addDays(1))
        dialog.accept()
        values = dialog.values()
        self.assertEqual(values["options"].term, "*.txt | *.md")
        self.assertEqual(values["options"].match_mode, "wildcard")
        self.assertEqual(values["interval_minutes"], 12)
        self.assertTrue(values["start_at"])
        self.assertIsNone(values["source_search_id"])


if __name__ == "__main__":
    unittest.main()
