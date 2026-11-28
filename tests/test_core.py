from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from file_searcher.core import (
    BaselineBundle,
    BaselineFile,
    BaselineRecord,
    FileEntry,
    QueryMatcher,
    RowStatus,
    SearchOptions,
    build_deleted_rows,
    compare_current_entry,
    is_same_or_within,
    normalize_root_path,
    path_key,
    scan_files,
)


def entry_for(path: str, size: int, mtime: float) -> FileEntry:
    p = Path(path)
    return FileEntry(
        path=str(p),
        name=p.name,
        directory=str(p.parent),
        size=size,
        mtime=mtime,
    )


class QueryMatcherTests(unittest.TestCase):
    def test_contains_is_case_insensitive_by_default(self) -> None:
        options = SearchOptions(root="C:\\", term="Report", match_mode="contains")
        matcher = QueryMatcher(options)
        self.assertTrue(matcher.matches("annual_REPORT_2026.pdf"))
        self.assertTrue(matcher.matches("report.txt"))
        self.assertFalse(matcher.matches("summary.txt"))

    def test_contains_can_be_case_sensitive(self) -> None:
        options = SearchOptions(
            root="C:\\", term="Report", match_mode="contains", case_sensitive=True
        )
        matcher = QueryMatcher(options)
        self.assertTrue(matcher.matches("Report.txt"))
        self.assertFalse(matcher.matches("report.txt"))

    def test_wildcard_matches_complete_filename(self) -> None:
        options = SearchOptions(root="C:\\", term="*.txt", match_mode="wildcard")
        matcher = QueryMatcher(options)
        self.assertTrue(matcher.matches("notes.txt"))
        self.assertFalse(matcher.matches("notes.txt.bak"))

    def test_regex_and_invalid_regex(self) -> None:
        options = SearchOptions(root="C:\\", term=r"^IMG_\d{4}\.jpg$", match_mode="regex")
        matcher = QueryMatcher(options)
        self.assertTrue(matcher.matches("IMG_2026.jpg"))
        self.assertFalse(matcher.matches("IMG_abc.jpg"))
        with self.assertRaises(Exception):
            QueryMatcher(SearchOptions(root="C:\\", term="[", match_mode="regex"))


class PathTests(unittest.TestCase):
    def test_path_normalization(self) -> None:
        self.assertEqual(
            normalize_root_path('  "D:\\python"  '), os.path.normpath("D:\\python")
        )
        self.assertEqual(normalize_root_path(""), "")

    def test_containment(self) -> None:
        self.assertTrue(is_same_or_within("D:\\python", "D:\\python"))
        self.assertTrue(is_same_or_within("D:\\python", "D:\\python\\src"))
        self.assertFalse(is_same_or_within("D:\\python", "D:\\python-other"))
        self.assertFalse(is_same_or_within("D:\\python", "D:\\other"))
        self.assertEqual(path_key("D:\\Python\\SRC"), "d:\\python\\src")


class ScannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "alpha.txt").write_text("a", encoding="utf-8")
        (self.root / "beta.log").write_text("b", encoding="utf-8")
        sub = self.root / "sub"
        sub.mkdir()
        (sub / "gamma.txt").write_text("c", encoding="utf-8")
        hidden = self.root / ".hidden"
        hidden.mkdir()
        (hidden / "secret.txt").write_text("d", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_scan_finds_matching_files(self) -> None:
        options = SearchOptions(root=str(self.root), term=".txt")
        matcher = QueryMatcher(options)
        found = [
            result.name
            for result in scan_files(options, matcher, should_stop=lambda: False)
        ]
        self.assertEqual(sorted(found), ["alpha.txt", "gamma.txt"])

    def test_hidden_directory_is_skipped_by_default(self) -> None:
        options = SearchOptions(root=str(self.root), term="secret")
        matcher = QueryMatcher(options)
        self.assertEqual(
            [result.name for result in scan_files(options, matcher, lambda: False)], []
        )

    def test_hidden_can_be_included(self) -> None:
        options = SearchOptions(
            root=str(self.root), term="secret", include_hidden=True
        )
        matcher = QueryMatcher(options)
        names = [
            result.name for result in scan_files(options, matcher, lambda: False)
        ]
        self.assertEqual(names, ["secret.txt"])

    def test_cancellation_stops_scan(self) -> None:
        options = SearchOptions(root=str(self.root), term=".txt")
        matcher = QueryMatcher(options)
        found = list(scan_files(options, matcher, should_stop=lambda: True))
        self.assertEqual(found, [])


class ComparisonTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.gettempdir()) / "file-searcher-tests"
        self.file = self.root / "notes.txt"
        self.baseline = BaselineBundle(
            records=[
                BaselineRecord(
                    id=1,
                    root=str(self.root),
                    started_at="2026-01-01T10:00:00+08:00",
                    result_count=1,
                )
            ]
        )
        self.baseline.files[path_key(str(self.file))] = BaselineFile(
            path=str(self.file),
            name=self.file.name,
            directory=str(self.file.parent),
            size=10,
            mtime=100.0,
            search_id=1,
        )

    def test_first_new_modified_unchanged(self) -> None:
        empty = BaselineBundle()
        current = entry_for(str(self.file), 10, 100.0)
        self.assertEqual(compare_current_entry(current, empty), RowStatus.FIRST)
        self.assertEqual(
            compare_current_entry(current, self.baseline), RowStatus.UNCHANGED
        )
        self.assertEqual(
            compare_current_entry(entry_for(str(self.file), 12, 100.0), self.baseline),
            RowStatus.MODIFIED,
        )
        self.assertEqual(
            compare_current_entry(entry_for(str(self.file), 10, 200.0), self.baseline),
            RowStatus.MODIFIED,
        )
        new_file = entry_for(str(self.root / "new.txt"), 1, 1.0)
        self.assertEqual(compare_current_entry(new_file, self.baseline), RowStatus.NEW)

    def test_deleted_rows(self) -> None:
        deleted = build_deleted_rows(self.baseline, set())
        self.assertEqual(len(deleted), 1)
        self.assertEqual(deleted[0].status, RowStatus.DELETED)
        self.assertFalse(deleted[0].present)
        self.assertEqual(
            build_deleted_rows(self.baseline, {path_key(str(self.file))}), []
        )


if __name__ == "__main__":
    unittest.main()
