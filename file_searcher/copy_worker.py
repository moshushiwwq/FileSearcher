"""Background worker for file copies and organization jobs."""

from __future__ import annotations

import threading
import time
import traceback

from PyQt6.QtCore import QThread, pyqtSignal

from .copier import (
    CopyCancelled,
    CopyError,
    CopyFileResult,
    CopyOptions,
    CopySummary,
    build_plan,
    copy_entry,
)
from .core import format_size, now_iso
from .favorites import FavoriteCancelled


class CopyWorker(QThread):
    """Runs one copy plan in the background with pause/resume support."""

    plan_ready = pyqtSignal(object)
    progress_ready = pyqtSignal(object)
    file_ready = pyqtSignal(object)
    copy_finished = pyqtSignal(object)
    copy_failed = pyqtSignal(str)

    def __init__(
        self,
        options: CopyOptions,
        database_path,
        parent=None,
        *,
        task_id: int | None = None,
        task_name: str = "",
        automated: bool = False,
    ) -> None:
        super().__init__(parent)
        self.options = options
        self.database_path = str(database_path)
        self.task_id = task_id
        self.task_name = task_name
        # 定时复制任务的结果写入 source=schedule 的独立记录，
        # “复制记录”按来源筛选时据此区分手动复制与定时任务。
        self.automated = bool(automated)
        self._stop_event = threading.Event()
        self._pause_lock = threading.Lock()
        self._paused = False
        self._resume_event = threading.Event()
        self._resume_event.set()
        self._last_emit = 0.0
        self._last_speed_time = time.perf_counter()
        self._last_speed_bytes = 0
        self._speed = 0.0

    # ------------------------------------------------------------ controls ---
    def stop(self) -> None:
        self._stop_event.set()
        self._resume_event.set()

    def pause(self) -> None:
        with self._pause_lock:
            self._paused = True
            self._resume_event.clear()

    def resume(self) -> None:
        with self._pause_lock:
            self._paused = False
            self._resume_event.set()

    def is_paused(self) -> bool:
        with self._pause_lock:
            return self._paused

    def is_stop_requested(self) -> bool:
        return self._stop_event.is_set()

    def _wait_while_paused(self) -> None:
        while True:
            with self._pause_lock:
                paused = self._paused
            if not paused or self._stop_event.is_set():
                return
            self._resume_event.wait(0.2)

    # ---------------------------------------------------------------- run ---
    def run(self) -> None:  # noqa: C901 - linear orchestration
        started_at = now_iso()
        started_clock = time.perf_counter()
        copied = 0
        skipped = 0
        failed = 0
        copied_bytes = 0
        total_files = 0
        total_bytes = 0
        canceled = False
        current_file = ""
        # 单个文件的进度：当前文件已复制字节 / 该文件总字节。
        current_file_size = 0
        current_file_done = 0

        def emit_progress(phase: str, *, force: bool = False) -> None:
            now = time.perf_counter()
            if not force and now - self._last_emit < 0.12:
                return
            elapsed = now - self._last_speed_time
            if elapsed >= 0.4:
                delta = copied_bytes - self._last_speed_bytes
                self._speed = max(0.0, delta / elapsed) if elapsed > 0 else 0.0
                self._last_speed_time = now
                self._last_speed_bytes = copied_bytes
            done_files = copied + skipped + failed
            percent = (
                min(100.0, done_files / total_files * 100.0) if total_files else 0.0
            )
            # 单文件进度：按字节算。0 字节的文件没有可显示的字节进度，
            # 用 -1 表示“不适用”，界面显示为不可见的空进度。
            file_percent = (
                min(100.0, current_file_done / current_file_size * 100.0)
                if current_file_size
                else (-1.0 if current_file else 0.0)
            )
            self.progress_ready.emit(
                {
                    "phase": phase,
                    "current": current_file,
                    "copied": copied,
                    "skipped": skipped,
                    "failed": failed,
                    "done_files": done_files,
                    "total_files": total_files,
                    "done_bytes": copied_bytes,
                    "total_bytes": total_bytes,
                    "percent": percent,
                    "speed": self._speed,
                    "file_size": current_file_size,
                    "file_done": current_file_done,
                    "file_percent": file_percent,
                }
            )
            self._last_emit = now

        try:
            plan = build_plan(
                self.options,
                should_stop=self._stop_event.is_set,
                scan_progress=lambda data: self.progress_ready.emit(
                    {
                        "phase": "scanning",
                        "dirs": data.get("dirs", 0),
                        "files": data.get("files", 0),
                        "matched": data.get("matched", 0),
                        "percent": 0.0,
                    }
                ),
            )
            total_files = plan.total_files
            total_bytes = plan.copy_bytes
            self.plan_ready.emit(plan)

            for entry in plan.entries:
                if self._stop_event.is_set():
                    canceled = True
                    break
                self._wait_while_paused()
                if self._stop_event.is_set():
                    canceled = True
                    break

                if not entry.will_copy:
                    skipped += 1
                    self.file_ready.emit(
                        CopyFileResult(
                            source=entry.candidate.path,
                            destination=entry.destination,
                            status="skipped",
                            message=entry.reason,
                            size=entry.candidate.size,
                        )
                    )
                    if (copied + skipped + failed) % 40 == 0:
                        emit_progress("copying")
                    continue

                current_file = entry.candidate.path
                current_file_size = int(entry.candidate.size)
                current_file_done = 0
                emit_progress("copying", force=True)

                def on_chunk(delta: int) -> None:
                    nonlocal copied_bytes, current_file_done
                    copied_bytes += delta
                    current_file_done += delta
                    emit_progress("copying")

                try:
                    written = copy_entry(
                        entry,
                        progress_cb=on_chunk,
                        should_stop=self._stop_event.is_set,
                    )
                except CopyCancelled:
                    canceled = True
                    break
                except OSError as exc:
                    failed += 1
                    self.file_ready.emit(
                        CopyFileResult(
                            source=entry.candidate.path,
                            destination=entry.destination,
                            status="failed",
                            message=str(exc),
                            size=entry.candidate.size,
                        )
                    )
                    emit_progress("copying", force=True)
                    continue

                copied += 1
                self.file_ready.emit(
                    CopyFileResult(
                        source=entry.candidate.path,
                        destination=entry.destination,
                        status="copied",
                        message="复制成功",
                        size=written,
                    )
                )
                emit_progress("copying", force=True)

            if canceled:
                self._speed = 0.0
            duration_ms = int((time.perf_counter() - started_clock) * 1000)
            summary = CopySummary(
                options=self.options,
                task_id=self.task_id,
                task_name=self.task_name,
                started_at=started_at,
                finished_at=now_iso(),
                duration_ms=duration_ms,
                total_files=total_files,
                copied_files=copied,
                skipped_files=skipped,
                failed_files=failed,
                total_bytes=total_bytes,
                copied_bytes=copied_bytes,
                canceled=canceled,
                message=(
                    f"已复制 {copied} 个，跳过 {skipped} 个，失败 {failed} 个，"
                    f"共 {format_size(copied_bytes)}。"
                ),
                automated=self.automated,
            )
            self.copy_finished.emit(summary)
        except CopyCancelled:
            self.copy_finished.emit(
                CopySummary(
                    options=self.options,
                    task_id=self.task_id,
                    task_name=self.task_name,
                    started_at=started_at,
                    finished_at=now_iso(),
                    duration_ms=int((time.perf_counter() - started_clock) * 1000),
                    total_files=total_files,
                    copied_files=copied,
                    skipped_files=skipped,
                    failed_files=failed,
                    total_bytes=total_bytes,
                    copied_bytes=copied_bytes,
                    canceled=True,
                    message="扫描阶段已停止。",
                    automated=self.automated,
                )
            )
        except CopyError as exc:
            self.copy_failed.emit(str(exc))
        except Exception as exc:
            traceback.print_exc()
            self.copy_failed.emit(f"复制过程中发生错误：{exc}")


class FavoriteCopyWorker(QThread):
    """把“收藏文件”的复制放到后台线程，并回报与复制任务一致的进度。

    收藏会把文件复制到收藏夹目录，本质上也是一次复制。这里复用
    ``CopyWorker`` 的信号字段，让收藏进度直接显示在“复制结果”的标签页上，
    同时避免大文件复制把界面卡住。
    """

    progress_ready = pyqtSignal(object)
    file_ready = pyqtSignal(object)
    favorite_finished = pyqtSignal(object)

    def __init__(self, manager, folder, paths, parent=None) -> None:
        super().__init__(parent)
        self.manager = manager
        self.folder = folder
        self.paths = list(paths)
        self._stop_event = threading.Event()

    # 与 CopyWorker 相同的控制接口：关闭标签页 = stop()。
    def stop(self) -> None:
        self._stop_event.set()

    def is_stop_requested(self) -> bool:
        return self._stop_event.is_set()

    def is_paused(self) -> bool:
        return False

    def pause(self) -> None:
        pass

    def resume(self) -> None:
        pass

    def _report(self, payload: dict) -> None:
        self.progress_ready.emit(payload)
        status = str(payload.get("status", ""))
        if status not in {"copied", "skipped", "failed"}:
            return
        self.file_ready.emit(
            CopyFileResult(
                source=str(payload.get("source", "")),
                destination=str(payload.get("target", "")),
                status=status,
                message=str(payload.get("message", "")),
                size=int(payload.get("file_size") or 0),
            )
        )

    def run(self) -> None:
        try:
            added, skipped, errors = self.manager.add_files(
                self.folder,
                self.paths,
                progress=self._report,
                should_stop=self._stop_event.is_set,
            )
        except FavoriteCancelled:
            self.favorite_finished.emit(
                {"canceled": True, "added": [], "skipped": [], "errors": []}
            )
            return
        except Exception as exc:
            traceback.print_exc()
            self.favorite_finished.emit(
                {
                    "canceled": False,
                    "error": str(exc),
                    "added": [],
                    "skipped": [],
                    "errors": [str(exc)],
                }
            )
            return
        self.favorite_finished.emit(
            {
                "canceled": False,
                "added": added,
                "skipped": skipped,
                "errors": errors,
            }
        )
