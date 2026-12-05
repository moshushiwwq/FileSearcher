"""Search, matching and comparison primitives used by the desktop app.

This module deliberately has no Qt dependency so it can be tested on its own.
The scanner uses :func:`os.scandir` iteratively.  It avoids the overhead of
``os.walk`` and skips reparse points so directory junctions cannot create an
endless traversal.
"""

from __future__ import annotations

import fnmatch
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Callable, Iterator, Sequence

FILE_ATTRIBUTE_HIDDEN = 0x00000002
FILE_ATTRIBUTE_SYSTEM = 0x00000004

MATCH_MODES: dict[str, str] = {
    "contains": "包含",
    "wildcard": "通配符",
    "regex": "正则表达式",
}

STATUS_LABELS: dict["RowStatus", str] = {}


class SearchError(Exception):
    """A user-facing search error."""


class RowStatus(str, Enum):
    FIRST = "first"
    NEW = "new"
    DELETED = "deleted"
    MODIFIED = "modified"
    UNCHANGED = "unchanged"


STATUS_LABELS.update(
    {
        RowStatus.FIRST: "首次记录",
        RowStatus.NEW: "新增",
        RowStatus.DELETED: "已删除",
        RowStatus.MODIFIED: "已修改",
        RowStatus.UNCHANGED: "未变化",
    }
)

STATUS_SORT_ORDER: dict[RowStatus, int] = {
    RowStatus.NEW: 0,
    RowStatus.DELETED: 1,
    RowStatus.MODIFIED: 2,
    RowStatus.FIRST: 3,
    RowStatus.UNCHANGED: 4,
}


@dataclass(frozen=True, slots=True)
class SearchOptions:
    """Immutable description of one search.

    ``term`` may contain several keywords.  For the "contains" and "wildcard"
    modes keywords are separated by ``|`` or a line break; for the "regex"
    mode each line is one regular expression (``|`` keeps its normal regex
    meaning inside a line).  The constructor stores the canonical text so the
    same multi-keyword search always maps to the same history record.
    """

    root: str
    term: str
    match_mode: str = "contains"
    case_sensitive: bool = False
    include_hidden: bool = False
    include_folders: bool = False
    folders_only: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "term", normalize_query(self.term, self.match_mode))
        # "Only folders" implies that folder names take part in matching.  The
        # normaliser keeps callers from having to remember that pairing.
        if self.folders_only and not self.include_folders:
            object.__setattr__(self, "include_folders", True)


_MULTI_KEYWORD_SPLIT = re.compile(r"[|\r\n]+")
_REGEX_LINE_SPLIT = re.compile(r"[\r\n]+")


def split_search_terms(term: str, match_mode: str = "contains") -> tuple[str, ...]:
    """Split a query into its individual keywords.

    In regular-expression mode only line breaks separate keywords, because
    ``|`` is a meaningful regex operator.  In the other modes ``|`` is used as
    the separator as well; Windows file names cannot contain that character.
    Empty fragments are ignored, so trailing separators are harmless.
    """

    text = (term or "").strip()
    if not text:
        return ()
    pattern = _REGEX_LINE_SPLIT if match_mode == "regex" else _MULTI_KEYWORD_SPLIT
    return tuple(part.strip() for part in pattern.split(text) if part.strip())


def normalize_query(term: str, match_mode: str = "contains") -> str:
    """Return the canonical stored form of a (possibly multi-keyword) query."""

    parts = split_search_terms(term, match_mode)
    if not parts:
        return ""
    if match_mode == "regex":
        return "\n".join(parts)
    return " | ".join(parts)


def display_query(term: str) -> str:
    """Return a single-line query representation for labels and tables."""

    text = (term or "").strip()
    if not text:
        return ""
    return " | ".join(part.strip() for part in text.splitlines() if part.strip())


def format_minutes(minutes: int) -> str:
    """Format minutes after midnight as ``HH:MM``."""

    value = int(minutes) % (24 * 60)
    return f"{value // 60:02d}:{value % 60:02d}"


def parse_minutes(value: str) -> int:
    """Parse ``HH:MM`` into minutes after midnight, clamped to one day."""

    hours_text, _, minutes_text = (value or "").strip().partition(":")
    try:
        hours = int(hours_text)
        minutes = int(minutes_text or 0)
    except ValueError:
        return 0
    return max(0, min(24 * 60 - 1, hours * 60 + minutes))


def minute_in_quiet_period(start_minute: int, end_minute: int, moment: int) -> bool:
    """Return True when a minute falls into one (possibly overnight) period.

    A period whose start and end are equal covers the whole day.  The end
    minute is exclusive, which matches how users read "22:00 - 08:00".
    """

    start = int(start_minute) % (24 * 60)
    end = int(end_minute) % (24 * 60)
    current = int(moment) % (24 * 60)
    if start == end:
        return True
    if start < end:
        return start <= current < end
    return current >= start or current < end


def quiet_time(periods, moment: int) -> bool:
    """Return True when any period covers ``moment`` (minutes after midnight)."""

    return any(
        minute_in_quiet_period(start, end, moment) for start, end in periods
    )


@dataclass(slots=True)
class FileEntry:
    """A file (or, optionally, a folder) found during a live scan."""

    path: str
    name: str
    directory: str
    size: int
    mtime: float
    is_dir: bool = False


@dataclass(slots=True)
class BaselineFile:
    """A file kept in a previous search record."""

    path: str
    name: str
    directory: str
    size: int
    mtime: float
    search_id: int
    is_dir: bool = False


@dataclass(slots=True)
class BaselineRecord:
    """Metadata for a previous search used as a comparison baseline."""

    id: int
    root: str
    started_at: str
    result_count: int


@dataclass(slots=True)
class BaselineBundle:
    """Everything needed to compare a new scan with earlier searches."""

    records: list[BaselineRecord] = field(default_factory=list)
    files: dict[str, BaselineFile] = field(default_factory=dict)

    @property
    def has_history(self) -> bool:
        return bool(self.records)

    @property
    def latest_started_at(self) -> str:
        if not self.records:
            return ""
        return max(record.started_at for record in self.records)

    @property
    def record_ids(self) -> list[int]:
        return [record.id for record in self.records]


@dataclass(slots=True)
class ResultRow:
    """A row shown in the result table and written to history."""

    path: str
    name: str
    directory: str
    size: int
    mtime: float
    status: RowStatus
    present: bool = True
    is_dir: bool = False


@dataclass(slots=True)
class ScanStats:
    dirs_scanned: int = 0
    files_scanned: int = 0
    matched: int = 0
    errors: int = 0
    elapsed_ms: int = 0

    def snapshot(self) -> "ScanStats":
        return ScanStats(
            dirs_scanned=self.dirs_scanned,
            files_scanned=self.files_scanned,
            matched=self.matched,
            errors=self.errors,
            elapsed_ms=self.elapsed_ms,
        )


def normalize_root_path(path: str) -> str:
    """Return an absolute, normalized directory path.

    Empty input stays empty so the caller can present a validation message.
    Surrounding quotes are accepted because users often paste Explorer paths
    copied with quotes.
    """

    value = (path or "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    if not value:
        return ""
    value = os.path.expandvars(os.path.expanduser(value))
    return os.path.normpath(os.path.abspath(value))


def path_key(path: str) -> str:
    """Normalized key for case-insensitive comparisons on Windows."""

    return os.path.normcase(os.path.normpath(path))


def is_same_or_within(parent: str, child: str) -> bool:
    """Return True when *child* is *parent* or lives below it."""

    if not parent or not child:
        return False
    try:
        normalized_parent = os.path.normcase(os.path.abspath(parent))
        normalized_child = os.path.normcase(os.path.abspath(child))
        return os.path.commonpath([normalized_parent, normalized_child]) == normalized_parent
    except (OSError, ValueError):
        return False


def query_key(term: str, case_sensitive: bool) -> str:
    value = term.strip()
    return value if case_sensitive else value.casefold()


def format_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    value = float(size)
    for unit in ("KB", "MB", "GB", "TB"):
        value /= 1024.0
        if value < 1024.0 or unit == "TB":
            if value >= 100:
                return f"{value:.0f} {unit}"
            return f"{value:.1f} {unit}"
    return f"{size} B"


def format_duration(milliseconds: int) -> str:
    if milliseconds < 1000:
        return f"{milliseconds} 毫秒"
    seconds = milliseconds / 1000.0
    if seconds < 60:
        return f"{seconds:.2f} 秒"
    minutes = int(seconds // 60)
    remaining = seconds - minutes * 60
    return f"{minutes} 分 {remaining:.1f} 秒"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def display_datetime(value: str) -> str:
    if not value:
        return ""
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone()
        return parsed.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return value


def display_mtime(timestamp: float) -> str:
    try:
        return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return ""


def count_statuses(rows: Sequence[ResultRow]) -> dict[str, int]:
    counts = {
        "first": 0,
        "new": 0,
        "deleted": 0,
        "modified": 0,
        "unchanged": 0,
        "total": len(rows),
    }
    for row in rows:
        counts[row.status.value] += 1
    return counts


class QueryMatcher:
    """Compiled, fast matcher supporting several keywords per search."""

    __slots__ = ("mode", "case_sensitive", "terms", "_contains", "_patterns", "_regexes")

    def __init__(self, options: SearchOptions) -> None:
        terms = split_search_terms(options.term, options.match_mode)
        if not terms:
            raise SearchError("请输入文件名或文件夹名关键字。")
        mode = options.match_mode
        if mode not in MATCH_MODES:
            raise SearchError("未知的匹配方式。")

        self.mode = mode
        self.case_sensitive = options.case_sensitive
        self.terms = terms
        self._contains: tuple[str, ...] = ()
        self._patterns: tuple[str, ...] = ()
        self._regexes: tuple[re.Pattern[str], ...] = ()

        if mode == "contains":
            self._contains = tuple(
                term if options.case_sensitive else term.casefold()
                for term in terms
            )
        elif mode == "wildcard":
            self._patterns = tuple(
                term if options.case_sensitive else term.casefold()
                for term in terms
            )
        else:
            flags = 0 if options.case_sensitive else re.IGNORECASE
            compiled: list[re.Pattern[str]] = []
            for term in terms:
                try:
                    compiled.append(re.compile(term, flags))
                except re.error as exc:
                    raise SearchError(f"正则表达式无效：{exc}") from exc
            self._regexes = tuple(compiled)

    def matches(self, name: str) -> bool:
        if self.mode == "contains":
            candidate = name if self.case_sensitive else name.casefold()
            return any(term in candidate for term in self._contains)
        if self.mode == "wildcard":
            candidate = name if self.case_sensitive else name.casefold()
            return any(
                fnmatch.fnmatchcase(candidate, pattern)
                for pattern in self._patterns
            )
        return any(pattern.search(name) is not None for pattern in self._regexes)


def _has_hidden_or_system_attribute(stat_result: os.stat_result) -> bool:
    attributes = getattr(stat_result, "st_file_attributes", 0)
    return bool(attributes & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM))


def _has_reparse_attribute(stat_result: os.stat_result) -> bool:
    attributes = getattr(stat_result, "st_file_attributes", 0)
    return bool(attributes & 0x00000400)  # FILE_ATTRIBUTE_REPARSE_POINT


def scan_files(
    options: SearchOptions,
    matcher: QueryMatcher,
    should_stop: Callable[[], bool],
    progress_cb: Callable[[ScanStats], None] | None = None,
    progress_interval: float = 0.15,
) -> Iterator[FileEntry]:
    """Yield matching files under ``options.root``.

    The traversal is depth-first and iterative.  Reparse points are skipped,
    inaccessible entries are counted and ignored, and progress is reported at
    a bounded rate so a large drive does not flood the UI thread.
    """

    root = normalize_root_path(options.root)
    if not root:
        raise SearchError("请选择要搜索的目录。")
    if not os.path.isdir(root):
        raise SearchError(f"搜索目录不存在或不可访问：\n{root}")

    stats = ScanStats()
    stack: list[str] = [root]
    started = time.perf_counter()
    last_progress = started
    include_hidden = options.include_hidden
    folders_only = bool(options.folders_only)
    match_folders = bool(options.include_folders or folders_only)

    def stopped() -> bool:
        return should_stop()

    def report(force: bool = False) -> None:
        nonlocal last_progress
        if progress_cb is None:
            return
        now = time.perf_counter()
        if not force and now - last_progress < progress_interval:
            return
        last_progress = now
        stats.elapsed_ms = int((now - started) * 1000)
        progress_cb(stats.snapshot())

    try:
        while stack:
            if stopped():
                report(force=True)
                return
            current_dir = stack.pop()
            stats.dirs_scanned += 1
            try:
                with os.scandir(current_dir) as iterator:
                    for entry in iterator:
                        if stopped():
                            report(force=True)
                            return

                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if entry.is_symlink():
                                    continue
                                if hasattr(entry, "is_junction") and entry.is_junction():
                                    continue
                                directory_stat = entry.stat(follow_symlinks=False)
                                if _has_reparse_attribute(directory_stat):
                                    continue
                                if not include_hidden:
                                    if _has_hidden_or_system_attribute(directory_stat):
                                        continue
                                    if entry.name.startswith("."):
                                        continue
                                if (
                                    match_folders
                                    and not stopped()
                                    and matcher.matches(entry.name)
                                ):
                                    stats.matched += 1
                                    yield FileEntry(
                                        path=entry.path,
                                        name=entry.name,
                                        directory=current_dir,
                                        size=0,
                                        mtime=directory_stat.st_mtime,
                                        is_dir=True,
                                    )
                                stack.append(entry.path)
                                report()
                                continue

                            if not entry.is_file(follow_symlinks=False):
                                continue

                            stats.files_scanned += 1
                            if folders_only:
                                continue
                            if not include_hidden and entry.name.startswith("."):
                                continue
                            if not matcher.matches(entry.name):
                                continue

                            try:
                                file_stat = entry.stat(follow_symlinks=False)
                            except OSError:
                                stats.errors += 1
                                continue
                            if not include_hidden and _has_hidden_or_system_attribute(file_stat):
                                continue

                            stats.matched += 1
                            yield FileEntry(
                                path=entry.path,
                                name=entry.name,
                                directory=current_dir,
                                size=file_stat.st_size,
                                mtime=file_stat.st_mtime,
                            )
                        except OSError:
                            stats.errors += 1

                        # Report at a bounded rate instead of only every 1024
                        # files: small directories used to leave the status bar
                        # unchanged for several seconds.
                        report()
            except OSError:
                stats.errors += 1
                if current_dir == root:
                    raise SearchError(f"无法读取搜索目录：\n{root}") from None

        report(force=True)
    finally:
        if stats.elapsed_ms == 0:
            stats.elapsed_ms = int((time.perf_counter() - started) * 1000)


def compare_current_entry(entry: FileEntry, bundle: BaselineBundle) -> RowStatus:
    """Classify one live file against the previous results."""

    if not bundle.has_history:
        return RowStatus.FIRST
    previous = bundle.files.get(path_key(entry.path))
    if previous is None:
        return RowStatus.NEW
    if previous.is_dir != entry.is_dir:
        return RowStatus.MODIFIED
    if previous.size != entry.size or abs(previous.mtime - entry.mtime) > 0.001:
        return RowStatus.MODIFIED
    return RowStatus.UNCHANGED


def build_deleted_rows(
    bundle: BaselineBundle, seen_keys: set[str]
) -> list[ResultRow]:
    """Create rows for prior files that were not found by this scan."""

    rows: list[ResultRow] = []
    for key, previous in bundle.files.items():
        if key in seen_keys:
            continue
        rows.append(
            ResultRow(
                path=previous.path,
                name=previous.name,
                directory=previous.directory,
                size=previous.size,
                mtime=previous.mtime,
                status=RowStatus.DELETED,
                present=False,
                is_dir=previous.is_dir,
            )
        )
    rows.sort(key=lambda row: (row.name.casefold(), row.path.casefold()))
    return rows
