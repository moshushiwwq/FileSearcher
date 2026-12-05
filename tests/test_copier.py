from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

from file_searcher.copier import (
    CopyError,
    CopyOptions,
    build_plan,
    parse_filter_text,
    run_plan,
)
from file_searcher.database import HistoryDatabase


class CopyPlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.source = self.base / "source"
        self.dest = self.base / "dest"
        (self.source / "sub").mkdir(parents=True)
        (self.source / "a.txt").write_text("new-a", encoding="utf-8")
        (self.source / "sub" / "b.txt").write_text("new-b", encoding="utf-8")
        (self.source / "sub" / "note.md").write_text("new-md", encoding="utf-8")
        self.dest.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _options(self, mode: str = "mirror", **kwargs) -> CopyOptions:
        return CopyOptions(
            source=str(self.source),
            destination=str(self.dest),
            mode=mode,
            **kwargs,
        )

    def test_mirror_preserves_structure_and_skips_existing(self) -> None:
        (self.dest / "a.txt").write_text("old", encoding="utf-8")
        plan = build_plan(self._options("mirror"))
        self.assertEqual(plan.total_files, 3)
        self.assertEqual(plan.copy_files, 2)
        self.assertEqual(plan.skipped_files, 1)
        copied, skipped, failed, results = run_plan(plan)
        self.assertEqual((copied, skipped, failed), (2, 1, 0))
        self.assertEqual((self.dest / "a.txt").read_text(encoding="utf-8"), "old")
        self.assertTrue((self.dest / "sub" / "b.txt").is_file())
        self.assertEqual(len(results), 3)

    def test_overwrite_replaces_existing_file(self) -> None:
        (self.dest / "a.txt").write_text("old", encoding="utf-8")
        plan = build_plan(self._options("overwrite"))
        self.assertEqual(plan.copy_files, 3)
        copied, skipped, failed, _results = run_plan(plan)
        self.assertEqual((copied, skipped, failed), (3, 0, 0))
        self.assertEqual(
            (self.dest / "a.txt").read_text(encoding="utf-8"), "new-a"
        )

    def test_flatten_renames_duplicate_names(self) -> None:
        (self.source / "other").mkdir()
        (self.source / "other" / "a.txt").write_text("other-a", encoding="utf-8")
        (self.dest / "a.txt").write_text("old", encoding="utf-8")
        plan = build_plan(self._options("flatten"))
        destinations = {Path(entry.destination).name for entry in plan.entries}
        self.assertEqual(len(destinations), 4)
        copied, skipped, failed, _results = run_plan(plan)
        self.assertEqual((copied, skipped, failed), (4, 0, 0))
        self.assertEqual((self.dest / "a.txt").read_text(encoding="utf-8"), "old")
        self.assertTrue((self.dest / "a_1.txt").is_file())

    def test_incremental_skips_up_to_date_and_copies_changed(self) -> None:
        target = self.dest / "sub" / "b.txt"
        target.parent.mkdir(parents=True)
        target.write_text("new-b", encoding="utf-8")
        source = self.source / "sub" / "b.txt"
        os.utime(target, (source.stat().st_atime, source.stat().st_mtime))
        plan = build_plan(self._options("incremental"))
        entry = next(
            item for item in plan.entries if item.candidate.path == str(source)
        )
        self.assertEqual(entry.action, "skip")

        time.sleep(0.01)
        source.write_text("new-b-longer", encoding="utf-8")
        os.utime(source, None)
        plan = build_plan(self._options("incremental"))
        entry = next(
            item for item in plan.entries if item.candidate.path == str(source)
        )
        self.assertEqual(entry.action, "copy")

    def test_filename_and_suffix_filters_are_and_conditions(self) -> None:
        plan = build_plan(
            self._options(
                "mirror",
                filename_filters=parse_filter_text("b"),
                suffix_filters=parse_filter_text(".txt"),
            )
        )
        self.assertEqual(
            [Path(entry.candidate.path).name for entry in plan.entries],
            ["b.txt"],
        )

    def test_suffix_normalization(self) -> None:
        options = self._options(
            "mirror", suffix_filters=parse_filter_text("TXT, *.md")
        )
        self.assertIn(".txt", options.suffix_filters)
        self.assertIn(".md", options.suffix_filters)

    def test_destination_inside_source_is_rejected(self) -> None:
        nested = self.source / "target"
        with self.assertRaises(CopyError):
            build_plan(
                CopyOptions(
                    source=str(self.source),
                    destination=str(nested),
                    mode="mirror",
                )
            )

    def test_source_inside_destination_is_allowed(self) -> None:
        nested_source = self.dest / "child"
        nested_source.mkdir()
        (nested_source / "one.txt").write_text("x", encoding="utf-8")
        target = self.base / "outer"
        target.mkdir()
        plan = build_plan(
            CopyOptions(
                source=str(nested_source), destination=str(target), mode="mirror"
            )
        )
        self.assertEqual(plan.copy_files, 1)


class CopyDatabaseTests(unittest.TestCase):
    def test_copy_tasks_and_runs_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source = base / "source"
            source.mkdir()
            database = HistoryDatabase(base / "history.db")
            options = CopyOptions(
                source=str(source),
                destination=str(base / "dest"),
                mode="flatten",
                filename_filters=("报告",),
                suffix_filters=(".txt", ".md"),
            )
            task_id = database.create_copy_task(
                "",
                options,
                schedule_enabled=True,
                interval_minutes=15,
                start_at="2030-01-01T09:00:00+08:00",
            )
            tasks = database.list_copy_tasks()
            self.assertEqual(len(tasks), 1)
            self.assertEqual(tasks[0].name, "source")
            self.assertEqual(tasks[0].mode, "flatten")
            self.assertTrue(tasks[0].schedule_enabled)
            self.assertEqual(tasks[0].interval_minutes, 15)
            self.assertEqual(
                tasks[0].start_at, "2030-01-01T09:00:00+08:00"
            )
            self.assertEqual(tasks[0].filename_filters, ("报告",))
            self.assertEqual(tasks[0].suffix_filters, (".txt", ".md"))

            database.update_copy_task(
                task_id,
                "每日整理",
                CopyOptions(
                    source=str(source),
                    destination=str(base / "other"),
                    mode="incremental",
                ),
            )
            updated = database.get_copy_task(task_id)
            self.assertEqual(updated.name, "每日整理")
            self.assertEqual(updated.mode, "incremental")
            self.assertEqual(updated.filename_filters, ())
            self.assertFalse(updated.schedule_enabled)

            run_id = database.add_copy_run(
                task_id=task_id,
                task_name="每日整理",
                options=updated.options(),
                started_at="2026-01-01T10:00:00+08:00",
                finished_at="2026-01-01T10:00:01+08:00",
                status="completed",
                copied_count=2,
                skipped_count=1,
                failed_count=0,
                total_files=3,
                total_bytes=300,
                copied_bytes=200,
                message="done",
            )
            runs = database.list_copy_runs()
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0].id, run_id)
            self.assertEqual(runs[0].result_text, "成功 2 · 跳过 1 · 失败 0")
            database.mark_copy_task_run(
                task_id,
                run_at=runs[0].finished_at,
                status="已完成",
                copied_count=2,
                failed_count=0,
            )
            self.assertEqual(database.get_copy_task(task_id).last_copied, 2)

            self.assertTrue(database.delete_copy_run(run_id))
            self.assertEqual(database.list_copy_runs(), [])
            self.assertTrue(database.delete_copy_task(task_id))
            self.assertEqual(database.list_copy_tasks(), [])


if __name__ == "__main__":
    unittest.main()
