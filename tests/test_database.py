from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from file_searcher.core import (
    ResultRow,
    RowStatus,
    ScanStats,
    SearchOptions,
)
from file_searcher.database import HistoryDatabase


def make_row(path: Path, status: RowStatus = RowStatus.FIRST, present: bool = True) -> ResultRow:
    return ResultRow(
        path=str(path),
        name=path.name,
        directory=str(path.parent),
        size=123,
        mtime=456.0,
        status=status,
        present=present,
    )


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.db_path = self.base / "history.db"
        self.db = HistoryDatabase(self.db_path)
        self.root = self.base / "root"
        self.sub = self.root / "sub"
        self.sub.mkdir(parents=True)
        self.file_a = self.root / "a.txt"
        self.file_b = self.sub / "b.txt"
        self.file_a.write_text("a", encoding="utf-8")
        self.file_b.write_text("b", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _save(
        self,
        options: SearchOptions,
        rows: list[ResultRow],
        *,
        canceled: bool = False,
        compared_ids: tuple[int, ...] = (),
        started_at: str = "2026-01-01T10:00:00+08:00",
    ) -> int:
        return self.db.save_search(
            options=options,
            started_at=started_at,
            finished_at=started_at,
            duration_ms=100,
            stats=ScanStats(dirs_scanned=1, files_scanned=2, matched=len(rows), elapsed_ms=100),
            rows=rows,
            compared_ids=compared_ids,
            canceled=canceled,
        )

    def test_save_list_get_and_delete(self) -> None:
        options = SearchOptions(root=str(self.root), term=".txt")
        record_id = self._save(
            options,
            [
                make_row(self.file_a, RowStatus.FIRST),
                make_row(self.file_b, RowStatus.NEW),
            ],
        )
        records = self.db.list_searches()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].id, record_id)
        self.assertEqual(records[0].result_count, 2)
        self.assertEqual(records[0].first_count, 1)
        self.assertEqual(records[0].new_count, 1)
        self.assertEqual(self.db.count_searches(), 1)

        loaded = self.db.get_search(record_id)
        self.assertIsNotNone(loaded)
        summary, rows = loaded
        self.assertEqual(summary.query, ".txt")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].status, RowStatus.FIRST)

        self.assertTrue(self.db.delete_search(record_id))
        self.assertIsNone(self.db.get_search(record_id))
        self.assertEqual(self.db.count_searches(), 0)

    def test_delete_cascades_results(self) -> None:
        options = SearchOptions(root=str(self.root), term=".txt")
        record_id = self._save(options, [make_row(self.file_a)])
        connection = sqlite3.connect(self.db_path)
        try:
            count = connection.execute(
                "SELECT COUNT(*) FROM results WHERE search_id = ?", (record_id,)
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(count, 1)
        self.db.delete_search(record_id)
        connection = sqlite3.connect(self.db_path)
        try:
            count = connection.execute("SELECT COUNT(*) FROM results").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(count, 0)

    def test_baseline_exact_root_and_case_insensitive_query(self) -> None:
        options = SearchOptions(root=str(self.root), term="Report.txt")
        self._save(options, [make_row(self.file_a)])
        current = SearchOptions(root=str(self.root), term="report.TXT")
        bundle = self.db.find_baselines(current)
        self.assertEqual(len(bundle.records), 1)
        self.assertEqual(len(bundle.files), 1)

    def test_baseline_from_subfolder_is_merged_into_parent(self) -> None:
        sub_options = SearchOptions(root=str(self.sub), term="b.txt")
        self._save(sub_options, [make_row(self.file_b)], started_at="2026-01-01T10:00:00+08:00")
        parent_options = SearchOptions(root=str(self.root), term="b.txt")
        bundle = self.db.find_baselines(parent_options)
        self.assertEqual(len(bundle.records), 1)
        self.assertEqual(len(bundle.files), 1)
        self.assertEqual(next(iter(bundle.files.values())).path, str(self.file_b))

    def test_baseline_ancestor_is_not_used(self) -> None:
        parent_options = SearchOptions(root=str(self.root), term=".txt")
        self._save(parent_options, [make_row(self.file_a), make_row(self.file_b)])
        child_options = SearchOptions(root=str(self.sub), term=".txt")
        bundle = self.db.find_baselines(child_options)
        self.assertEqual(bundle.records, [])
        self.assertEqual(bundle.files, {})

    def test_newest_record_per_root_wins(self) -> None:
        options = SearchOptions(root=str(self.root), term=".txt")
        old_id = self._save(options, [make_row(self.file_a)], started_at="2026-01-01T10:00:00+08:00")
        new_id = self._save(options, [make_row(self.file_b)], started_at="2026-01-02T10:00:00+08:00")
        bundle = self.db.find_baselines(options)
        self.assertEqual([record.id for record in bundle.records], [new_id])
        self.assertNotIn(str(self.file_a), {file.path for file in bundle.files.values()})
        self.assertNotIn(old_id, [record.id for record in bundle.records])

    def test_canceled_records_are_not_baselines(self) -> None:
        options = SearchOptions(root=str(self.root), term=".txt")
        self._save(options, [make_row(self.file_a)], canceled=True)
        bundle = self.db.find_baselines(options)
        self.assertEqual(bundle.records, [])

    def test_option_mismatch_does_not_use_baseline(self) -> None:
        options = SearchOptions(root=str(self.root), term=".txt")
        self._save(options, [make_row(self.file_a)])
        changed_hidden = SearchOptions(root=str(self.root), term=".txt", include_hidden=True)
        self.assertEqual(self.db.find_baselines(changed_hidden).records, [])
        changed_mode = SearchOptions(root=str(self.root), term="*.txt", match_mode="wildcard")
        self.assertEqual(self.db.find_baselines(changed_mode).records, [])

    def test_deleted_rows_are_not_baseline_files(self) -> None:
        options = SearchOptions(root=str(self.root), term=".txt")
        row = make_row(self.file_a, RowStatus.DELETED, present=False)
        self._save(options, [row])
        bundle = self.db.find_baselines(options)
        self.assertEqual(len(bundle.records), 1)
        self.assertEqual(bundle.files, {})

    def test_clear_all(self) -> None:
        options = SearchOptions(root=str(self.root), term=".txt")
        self._save(options, [make_row(self.file_a)])
        self._save(options, [make_row(self.file_b)])
        self.assertEqual(self.db.clear_all(), 2)
        self.assertEqual(self.db.count_searches(), 0)
        self.assertEqual(self.db.list_searches(), [])


if __name__ == "__main__":
    unittest.main()
