"""File copy and organization primitives.

The UI layer (``copy_worker`` and ``main_window``) only orchestrates these
functions.  Everything here is Qt-free so the copy rules can be tested without
a running application.
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from typing import Callable, Iterable, Iterator, Sequence

from .core import format_duration, format_size, is_same_or_within, normalize_root_path

FILE_ATTRIBUTE_HIDDEN = 0x00000002
FILE_ATTRIBUTE_SYSTEM = 0x00000004
FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
PART_SUFFIX = ".fscopy-part"
CHUNK_SIZE = 1024 * 1024

COPY_MODE_LABELS: dict[str, str] = {
    "mirror": "完整文件夹结构复制",
    "flatten": "文件内容合并复制",
    "incremental": "增量差异复制",
    "overwrite": "覆盖式复制",
}

COPY_MODE_HINTS: dict[str, str] = {
    "mirror": "保留源目录层级；目标中已存在的同名文件跳过，不覆盖。",
    "flatten": "所有匹配文件放到目标目录同一层；重名自动追加 _1、_2。",
    "incremental": "保留源目录层级；只复制新增或比目标更新的文件。",
    "overwrite": "保留源目录层级；目标中的同名文件直接覆盖。",
}


class CopyError(Exception):
    """A user-facing copy configuration or execution error."""


class CopyCancelled(Exception):
    """Raised internally when the user stops a running copy."""


@dataclass(frozen=True, slots=True)
class CopyOptions:
    """Immutable description of one copy job."""

    source: str
    destination: str
    mode: str = "mirror"
    filename_filters: tuple[str, ...] = ()
    suffix_filters: tuple[str, ...] = ()
    skip_hidden: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "source", normalize_root_path(self.source))
        object.__setattr__(self, "destination", normalize_root_path(self.destination))
        object.__setattr__(
            self, "filename_filters", normalize_filename_filters(self.filename_filters)
        )
        object.__setattr__(
            self, "suffix_filters", normalize_suffix_filters(self.suffix_filters)
        )
        if self.mode not in COPY_MODE_LABELS:
            raise CopyError("未知的复制方式。")

    @property
    def mode_label(self) -> str:
        return COPY_MODE_LABELS.get(self.mode, self.mode)


@dataclass(slots=True)
class CopyCandidate:
    path: str
    name: str
    relative: str
    size: int
    mtime: float


@dataclass(slots=True)
class CopyPlanEntry:
    candidate: CopyCandidate
    destination: str
    action: str  # "copy" or "skip"
    reason: str = ""

    @property
    def will_copy(self) -> bool:
        return self.action == "copy"


@dataclass(slots=True)
class CopyPlan:
    options: CopyOptions
    entries: list[CopyPlanEntry] = field(default_factory=list)
    total_files: int = 0
    copy_files: int = 0
    skipped_files: int = 0
    total_bytes: int = 0
    copy_bytes: int = 0
    skipped_bytes: int = 0

    def entries_to_copy(self) -> Iterator[CopyPlanEntry]:
        for entry in self.entries:
            if entry.will_copy:
                yield entry


@dataclass(slots=True)
class CopyFileResult:
    source: str
    destination: str
    status: str  # "copied", "skipped", "failed"
    message: str
    size: int = 0


@dataclass(slots=True)
class CopySummary:
    options: CopyOptions
    task_id: int | None
    task_name: str
    started_at: str
    finished_at: str
    duration_ms: int
    total_files: int
    copied_files: int
    skipped_files: int
    failed_files: int
    total_bytes: int
    copied_bytes: int
    canceled: bool
    message: str = ""
    automated: bool = False

    @property
    def source_label(self) -> str:
        return "schedule" if self.automated else "manual"

    @property
    def status_label(self) -> str:
        if self.canceled:
            return "已取消"
        if self.failed_files:
            return "部分失败"
        return "已完成"

    @property
    def duration_text(self) -> str:
        return format_duration(self.duration_ms)

    @property
    def changed_count(self) -> int:
        return self.copied_files + self.failed_files


def parse_filter_text(text: str) -> tuple[str, ...]:
    """Split a comma / semicolon / pipe separated filter field."""

    value = (text or "").strip()
    if not value:
        return ()
    parts = re.split(r"[,，;；|\r\n]+", value)
    return tuple(part.strip() for part in parts if part.strip())


def normalize_filename_filters(values: Iterable[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values or ():
        text = str(value).strip()
        if not text:
            continue
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(text)
    return tuple(result)


def normalize_suffix_filters(values: Iterable[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values or ():
        text = str(value).strip().lower()
        if not text:
            continue
        text = text.lstrip("*")
        if not text.startswith("."):
            text = "." + text
        if text == ".":
            continue
        if text in seen:
            continue
        seen.add(text)
        result.append(text)
    return tuple(result)


def serialize_filters(values: Sequence[str]) -> str:
    return "\n".join(values)


def deserialize_filters(value: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in (value or "").splitlines() if part.strip())


def _hidden_or_system(stat_result: os.stat_result) -> bool:
    attributes = getattr(stat_result, "st_file_attributes", 0)
    return bool(attributes & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM))


def _is_reparse(stat_result: os.stat_result) -> bool:
    attributes = getattr(stat_result, "st_file_attributes", 0)
    return bool(attributes & FILE_ATTRIBUTE_REPARSE_POINT)


def validate_copy_options(options: CopyOptions) -> None:
    source = options.source
    destination = options.destination
    if not source:
        raise CopyError("请选择要复制的源文件夹。")
    if not os.path.isdir(source):
        raise CopyError(f"源文件夹不存在或不可访问：\n{source}")
    if not destination:
        raise CopyError("请选择目标文件夹。")
    if os.path.exists(destination) and not os.path.isdir(destination):
        raise CopyError(f"目标路径不是文件夹：\n{destination}")
    if is_same_or_within(source, destination):
        raise CopyError("目标文件夹不能是源文件夹本身或它的子目录，否则会递归复制。")


def matches_filters(name: str, options: CopyOptions) -> bool:
    if options.filename_filters:
        candidate = name.casefold()
        if not any(text.casefold() in candidate for text in options.filename_filters):
            return False
    if options.suffix_filters:
        suffix = os.path.splitext(name)[1].casefold()
        if suffix not in options.suffix_filters:
            return False
    return True


def _scan_candidates(
    options: CopyOptions,
    should_stop: Callable[[], bool] | None,
    scan_progress: Callable[[dict], None] | None,
) -> list[CopyCandidate]:
    source = options.source
    candidates: list[CopyCandidate] = []
    stack = [source]
    dirs_scanned = 0
    files_scanned = 0
    last_report = 0

    while stack:
        if should_stop is not None and should_stop():
            raise CopyCancelled()
        current = stack.pop()
        dirs_scanned += 1
        try:
            with os.scandir(current) as iterator:
                for entry in iterator:
                    if should_stop is not None and should_stop():
                        raise CopyCancelled()
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.is_symlink():
                                continue
                            if hasattr(entry, "is_junction") and entry.is_junction():
                                continue
                            stat_result = entry.stat(follow_symlinks=False)
                            if _is_reparse(stat_result):
                                continue
                            if options.skip_hidden and (
                                _hidden_or_system(stat_result)
                                or entry.name.startswith(".")
                            ):
                                continue
                            stack.append(entry.path)
                            continue

                        if not entry.is_file(follow_symlinks=False):
                            continue
                        files_scanned += 1
                        if options.skip_hidden and entry.name.startswith("."):
                            continue
                        if not matches_filters(entry.name, options):
                            continue
                        stat_result = entry.stat(follow_symlinks=False)
                        if options.skip_hidden and _hidden_or_system(stat_result):
                            continue
                        candidates.append(
                            CopyCandidate(
                                path=entry.path,
                                name=entry.name,
                                relative=os.path.relpath(entry.path, source),
                                size=int(stat_result.st_size),
                                mtime=float(stat_result.st_mtime),
                            )
                        )
                    except OSError:
                        continue
        except OSError:
            continue

        if scan_progress is not None:
            last_report += 1
            if last_report >= 256:
                last_report = 0
                scan_progress(
                    {
                        "dirs": dirs_scanned,
                        "files": files_scanned,
                        "matched": len(candidates),
                    }
                )

    candidates.sort(key=lambda item: (item.relative.casefold(), item.path.casefold()))
    return candidates


def _unique_destination(directory: str, name: str, reserved: set[str]) -> str:
    base, extension = os.path.splitext(name)
    candidate = name
    counter = 1
    while (
        candidate.casefold() in reserved
        or os.path.exists(os.path.join(directory, candidate))
    ):
        candidate = f"{base}_{counter}{extension}"
        counter += 1
    reserved.add(candidate.casefold())
    return os.path.join(directory, candidate)


def build_plan(
    options: CopyOptions,
    should_stop: Callable[[], bool] | None = None,
    scan_progress: Callable[[dict], None] | None = None,
) -> CopyPlan:
    """Scan the source and decide what each matching file will do."""

    validate_copy_options(options)
    candidates = _scan_candidates(options, should_stop, scan_progress)
    destination_root = options.destination
    reserved: set[str] = set()
    if options.mode == "flatten":
        try:
            if os.path.isdir(destination_root):
                reserved = {
                    name.casefold() for name in os.listdir(destination_root)
                }
        except OSError:
            reserved = set()

    plan = CopyPlan(options=options, total_files=len(candidates))
    for candidate in candidates:
        if options.mode == "flatten":
            destination = _unique_destination(
                destination_root, candidate.name, reserved
            )
        else:
            destination = os.path.join(destination_root, candidate.relative)

        action = "copy"
        reason = ""
        if options.mode == "mirror" and os.path.exists(destination):
            action = "skip"
            reason = "目标已存在，保留目标文件"
        elif options.mode == "incremental" and os.path.exists(destination):
            try:
                target_stat = os.stat(destination)
                if (
                    int(target_stat.st_size) == candidate.size
                    and float(target_stat.st_mtime) >= candidate.mtime - 0.001
                ):
                    action = "skip"
                    reason = "目标已是最新"
            except OSError:
                action = "copy"

        plan.entries.append(
            CopyPlanEntry(
                candidate=candidate,
                destination=destination,
                action=action,
                reason=reason,
            )
        )
        if action == "copy":
            plan.copy_files += 1
            plan.copy_bytes += candidate.size
        else:
            plan.skipped_files += 1
            plan.skipped_bytes += candidate.size
    plan.total_bytes = plan.copy_bytes + plan.skipped_bytes
    return plan


def copy_entry(
    entry: CopyPlanEntry,
    progress_cb: Callable[[int], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> int:
    """Copy one planned file and return the number of bytes written."""

    if not entry.will_copy:
        return 0
    source = entry.candidate.path
    destination = entry.destination
    parent = os.path.dirname(destination)
    if parent:
        os.makedirs(parent, exist_ok=True)
    temporary = destination + PART_SUFFIX
    try:
        if os.path.exists(temporary):
            os.remove(temporary)
    except OSError:
        pass

    written = 0
    try:
        with open(source, "rb") as source_file, open(temporary, "xb") as target_file:
            while True:
                if should_stop is not None and should_stop():
                    raise CopyCancelled()
                chunk = source_file.read(CHUNK_SIZE)
                if not chunk:
                    break
                target_file.write(chunk)
                written += len(chunk)
                if progress_cb is not None:
                    progress_cb(len(chunk))
        os.replace(temporary, destination)
    except CopyCancelled:
        try:
            if os.path.exists(temporary):
                os.remove(temporary)
        except OSError:
            pass
        raise
    except Exception:
        try:
            if os.path.exists(temporary):
                os.remove(temporary)
        except OSError:
            pass
        raise
    try:
        shutil.copystat(source, destination, follow_symlinks=False)
    except OSError:
        pass
    return written


def run_plan(
    plan: CopyPlan,
    progress_cb: Callable[[CopyPlanEntry, int, int], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> tuple[int, int, int, list[CopyFileResult]]:
    """Synchronous helper used by tests and simple callers."""

    copied = 0
    skipped = 0
    failed = 0
    results: list[CopyFileResult] = []
    copied_bytes = 0
    for entry in plan.entries:
        if should_stop is not None and should_stop():
            break
        if not entry.will_copy:
            skipped += 1
            results.append(
                CopyFileResult(
                    source=entry.candidate.path,
                    destination=entry.destination,
                    status="skipped",
                    message=entry.reason,
                    size=entry.candidate.size,
                )
            )
            continue
        try:
            written = copy_entry(
                entry,
                progress_cb=(
                    (lambda delta: progress_cb(entry, delta, copied_bytes))
                    if progress_cb is not None
                    else None
                ),
                should_stop=should_stop,
            )
            copied += 1
            copied_bytes += written
            results.append(
                CopyFileResult(
                    source=entry.candidate.path,
                    destination=entry.destination,
                    status="copied",
                    message="复制成功",
                    size=written,
                )
            )
        except CopyCancelled:
            break
        except OSError as exc:
            failed += 1
            results.append(
                CopyFileResult(
                    source=entry.candidate.path,
                    destination=entry.destination,
                    status="failed",
                    message=str(exc),
                    size=entry.candidate.size,
                )
            )
    return copied, skipped, failed, results


def format_copy_status(status: str) -> str:
    return {
        "copied": "成功",
        "skipped": "跳过",
        "failed": "失败",
        "completed": "已完成",
        "canceled": "已取消",
        "partial": "部分失败",
    }.get(status, status)


def format_bytes(value: int) -> str:
    return format_size(max(0, int(value)))
