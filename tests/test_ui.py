from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEventLoop, QSettings, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from file_searcher.core import RowStatus
from file_searcher.main_window import MainWindow


class UiSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "tree"
        self.root.mkdir()
        self.settings = QSettings(
            str(self.base / "settings.ini"), QSettings.Format.IniFormat
        )
        self.window = MainWindow(
            database_path=self.base / "history.db", settings=self.settings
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

    def _search(self, term: str = "txt") -> None:
        self.window.root_edit.setText(str(self.root))
        self.window.query_edit.setText(term)
        self.window.mode_combo.setCurrentIndex(0)
        self.window.case_checkbox.setChecked(False)
        self.window.hidden_checkbox.setChecked(False)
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
        QTest.qWait(250)
        self.app.processEvents()
        self.assertIsNone(self.window.worker, "worker did not finish")
        self.assertFalse(self.window._is_searching)

    def _rows(self) -> dict[str, RowStatus]:
        rows: dict[str, RowStatus] = {}
        model = self.window.results_model
        for index in range(model.rowCount()):
            row = model.row_at(index)
            if row is not None:
                rows[row.name] = row.status
        return rows

    def test_search_saves_history_and_detects_changes(self) -> None:
        (self.root / "alpha.txt").write_text("a", encoding="utf-8")
        (self.root / "old.txt").write_text("b", encoding="utf-8")
        (self.root / "ignore.log").write_text("c", encoding="utf-8")

        self._search("txt")
        self.assertEqual(self.window.results_model.total_rows, 2)
        self.assertEqual(set(self._rows().values()), {RowStatus.FIRST})
        self.assertEqual(self.window.database.count_searches(), 1)

        (self.root / "old.txt").unlink()
        (self.root / "new.txt").write_text("d", encoding="utf-8")
        self._search("txt")
        rows = self._rows()
        self.assertEqual(rows["alpha.txt"], RowStatus.UNCHANGED)
        self.assertEqual(rows["new.txt"], RowStatus.NEW)
        self.assertEqual(rows["old.txt"], RowStatus.DELETED)
        self.assertEqual(self.window.database.count_searches(), 2)

        record = self.window.database.list_searches()[0]
        self.assertEqual(record.new_count, 1)
        self.assertEqual(record.deleted_count, 1)
        self.assertEqual(record.unchanged_count, 1)

    def test_parent_search_merges_child_history(self) -> None:
        child = self.root / "child"
        child.mkdir()
        (child / "inside.txt").write_text("a", encoding="utf-8")

        self.window.root_edit.setText(str(child))
        self.window.query_edit.setText("txt")
        self.window.start_search()
        worker = self.window.worker
        loop = QEventLoop()
        worker.finished.connect(loop.quit)
        QTimer.singleShot(15000, loop.quit)
        loop.exec()
        QTest.qWait(250)
        self.app.processEvents()

        (self.root / "outside.txt").write_text("b", encoding="utf-8")
        self._search("txt")
        rows = self._rows()
        self.assertIn("inside.txt", rows)
        self.assertIn("outside.txt", rows)
        self.assertEqual(len(self.window.database.list_searches()[0].compared_ids), 1)

    def test_history_snapshot_can_be_loaded(self) -> None:
        (self.root / "alpha.txt").write_text("a", encoding="utf-8")
        self._search("txt")
        record = self.window.database.list_searches()[0]
        self.window._load_history_record(record.id)
        self.app.processEvents()
        self.assertEqual(self.window.results_model.total_rows, 1)
        self.assertEqual(self.window._viewing_record_id, record.id)
        self.assertEqual(self.window.root_edit.text(), str(self.root))

    def test_history_record_can_be_deleted_from_ui(self) -> None:
        (self.root / "alpha.txt").write_text("a", encoding="utf-8")
        self._search("txt")
        self.assertEqual(self.window.database.count_searches(), 1)
        self.window.history_list.setCurrentRow(0)
        self.app.processEvents()
        self.window._confirm = lambda *args, **kwargs: True
        self.window._delete_selected_history()
        self.app.processEvents()
        self.assertEqual(self.window.database.count_searches(), 0)
        self.assertEqual(self.window.results_model.total_rows, 0)
        self.assertEqual(self.window.history_list.count(), 0)

    def test_window_geometry_is_restored_after_close(self) -> None:
        if QApplication.platformName() == "offscreen":
            self.skipTest("offscreen platform clamps windows to an 800x800 virtual screen")
        self.window.setGeometry(110, 55, 1180, 700)
        self.app.processEvents()
        expected_size = self.window.size()
        expected_position = self.window.pos()
        self.window.close()
        self.app.processEvents()
        self.settings.sync()

        reopened = MainWindow(
            database_path=self.base / "history.db", settings=self.settings
        )
        reopened.show()
        QTest.qWait(200)
        self.assertEqual(reopened.size(), expected_size)
        self.assertEqual(reopened.pos(), expected_position)
        reopened.close()
        self.app.processEvents()
        # tearDown closes self.window again; make that safe.
        self.window = reopened


if __name__ == "__main__":
    unittest.main()
