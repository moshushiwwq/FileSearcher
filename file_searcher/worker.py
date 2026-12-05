"""Background search worker built on QThread."""

from __future__ import annotations

import os
import threading
import time
import traceback
from dataclasses import dataclass

from PyQt6.QtCore import QThread, pyqtSignal

from .core import (
    BaselineBundle,
    BaselineRecord,
    QueryMatcher,
    ResultRow,
    ScanStats,
    SearchError,
    SearchOptions,
    build_deleted_rows,
    compare_current_entry,
    format_duration,
    now_iso,
    path_key,
    scan_files,
)
from .database import HistoryDatabase, ScheduledTaskRecord


def display_task_name(task: ScheduledTaskRecord | None) -> str:
    """Short, stable name stored next to a scheduled snapshot."""

    if task is None:
        return ""
    query = " ".join(str(task.query or "").split())
    if len(query) > 60:
        query = query[:57] + "..."
    return query or f"任务 #{task.id}"


@dataclass(slots=True)
class SearchSummary:
    options: SearchOptions
    record_id: int | None
    started_at: str
    finished_at: str
    duration_ms: int
    stats: ScanStats
    counts: dict[str, int]
    baseline_records: list[BaselineRecord]
    canceled: bool
    save_error: str = ""
    merged: bool = False
    source: str = "manual"
    task_id: int | None = None

    @property
    def baseline_count(self) -> int:
        return len(self.baseline_records)

    @property
    def duration_text(self) -> str:
        return format_duration(self.duration_ms)


class SearchWorker(QThread):
    """Runs one search, compares against history, and saves a new record."""

    batch_ready = pyqtSignal(object)
    progress_ready = pyqtSignal(object)
    baseline_ready = pyqtSignal(object)
    search_finished = pyqtSignal(object)
    search_canceled = pyqtSignal(object)
    search_failed = pyqtSignal(str)

    def __init__(
        self,
        options: SearchOptions,
        database_path: str | os.PathLike[str],
        parent=None,
        *,
        merge_history: bool = False,
        baseline_search_id: int | None = None,
        merge_search_id: int | None = None,
        schedule_task: "ScheduledTaskRecord | None" = None,
    ) -> None:
        super().__init__(parent)
        self.options = options
        self.database_path = str(database_path)
        # 定时任务执行：结果总是写成独立的 source=schedule 快照，
        # 绝不进入手动搜索的合并逻辑，也不覆盖任何已有记录。
        self.schedule_task = schedule_task
        self.merge_history = bool(merge_history) and schedule_task is None
        self.baseline_search_id = baseline_search_id
        self.merge_search_id = None if schedule_task is not None else merge_search_id
        self._stop_event = threading.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def is_stop_requested(self) -> bool:
        return self._stop_event.is_set()

    def run(self) -> None:  # noqa: C901 - the orchestration is intentionally linear
        started_at = now_iso()
        started_clock = time.perf_counter()
        rows: list[ResultRow] = []
        seen_keys: set[str] = set()
        counts = {
            "first": 0,
            "new": 0,
            "deleted": 0,
            "modified": 0,
            "unchanged": 0,
            "total": 0,
        }
        bundle = BaselineBundle()
        stats = ScanStats()

        try:
            matcher = QueryMatcher(self.options)
            if not os.path.isdir(self.options.root):
                raise SearchError(f"搜索目录不存在或不可访问：\n{self.options.root}")

            database = HistoryDatabase(self.database_path)
            bundle = database.find_baselines(
                self.options, baseline_search_id=self.baseline_search_id
            )
            self.baseline_ready.emit(bundle)

            pending: list[ResultRow] = []
            last_batch = time.perf_counter()

            def flush() -> None:
                nonlocal pending, last_batch
                if not pending:
                    return
                batch = pending
                pending = []
                last_batch = time.perf_counter()
                self.batch_ready.emit(batch)

            def report_progress(scan_stats: ScanStats) -> None:
                nonlocal stats
                stats = scan_stats.snapshot()
                self.progress_ready.emit(
                    {
                        "stats": scan_stats.snapshot(),
                        "rows": len(rows),
                        "counts": dict(counts),
                    }
                )

            for entry in scan_files(
                self.options,
                matcher,
                self._stop_event.is_set,
                progress_cb=report_progress,
            ):
                key = path_key(entry.path)
                if key in seen_keys:
                    continue
                seen_keys.add(key)

                status = compare_current_entry(entry, bundle)
                row = ResultRow(
                    path=entry.path,
                    name=entry.name,
                    directory=entry.directory,
                    size=entry.size,
                    mtime=entry.mtime,
                    status=status,
                    present=True,
                    is_dir=entry.is_dir,
                )
                rows.append(row)
                pending.append(row)
                counts[status.value] += 1
                counts["total"] += 1

                if len(pending) >= 260 or time.perf_counter() - last_batch >= 0.12:
                    flush()

            flush()
            canceled = self._stop_event.is_set()

            if not canceled:
                deleted_rows = build_deleted_rows(bundle, seen_keys)
                if deleted_rows:
                    counts["deleted"] += len(deleted_rows)
                    counts["total"] += len(deleted_rows)
                    for start in range(0, len(deleted_rows), 300):
                        batch = deleted_rows[start : start + 300]
                        rows.extend(batch)
                        self.batch_ready.emit(batch)

            duration_ms = int((time.perf_counter() - started_clock) * 1000)
            stats.elapsed_ms = duration_ms
            finished_at = now_iso()
            record_id: int | None = None
            save_error = ""
            merged = False
            try:
                if canceled:
                    merge_into = None
                elif self.merge_search_id is not None:
                    # Scheduled tasks evolve one specific history record instead
                    # of appending a full result snapshot every interval.
                    merge_into = self.merge_search_id
                elif self.merge_history:
                    merge_into = database.find_merge_target(self.options)
                else:
                    merge_into = None
                record_id = database.save_search(
                    options=self.options,
                    started_at=started_at,
                    finished_at=finished_at,
                    duration_ms=duration_ms,
                    stats=stats,
                    rows=rows,
                    compared_ids=bundle.record_ids,
                    canceled=canceled,
                    merge_into=merge_into,
                    source="schedule" if self.schedule_task is not None else "manual",
                    task_id=(
                        int(self.schedule_task.id)
                        if self.schedule_task is not None
                        else None
                    ),
                    task_name=(
                        display_task_name(self.schedule_task)
                        if self.schedule_task is not None
                        else ""
                    ),
                )
                merged = merge_into is not None and record_id == merge_into
            except Exception as exc:  # keep found results visible even if saving fails
                save_error = f"结果已显示，但保存历史记录失败：{exc}"
                traceback.print_exc()

            summary = SearchSummary(
                options=self.options,
                record_id=record_id,
                started_at=started_at,
                finished_at=finished_at,
                duration_ms=duration_ms,
                stats=stats.snapshot(),
                counts=counts,
                baseline_records=list(bundle.records),
                canceled=canceled,
                save_error=save_error,
                merged=merged,
                source="schedule" if self.schedule_task is not None else "manual",
                task_id=(
                    int(self.schedule_task.id)
                    if self.schedule_task is not None
                    else None
                ),
            )
            if canceled:
                self.search_canceled.emit(summary)
            else:
                self.search_finished.emit(summary)
        except SearchError as exc:
            self.search_failed.emit(str(exc))
        except Exception as exc:  # unexpected error, include detail for troubleshooting
            traceback.print_exc()
            self.search_failed.emit(f"搜索过程中发生错误：{exc}")
