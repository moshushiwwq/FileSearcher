"""SQLite persistence for search records and their result lists."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from .core import (
    BaselineBundle,
    BaselineFile,
    BaselineRecord,
    ResultRow,
    RowStatus,
    ScanStats,
    SearchOptions,
    count_statuses,
    is_same_or_within,
    normalize_query,
    normalize_root_path,
    now_iso,
    path_key,
    query_key,
)
from .copier import (
    CopyOptions,
    deserialize_filters,
    serialize_filters,
)


SCHEMA = """
CREATE TABLE IF NOT EXISTS searches (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    root            TEXT NOT NULL,
    query           TEXT NOT NULL,
    match_mode      TEXT NOT NULL,
    case_sensitive  INTEGER NOT NULL,
    include_hidden  INTEGER NOT NULL,
    include_folders INTEGER NOT NULL DEFAULT 0,
    folders_only    INTEGER NOT NULL DEFAULT 0,
    started_at      TEXT NOT NULL,
    finished_at     TEXT NOT NULL,
    duration_ms     INTEGER NOT NULL,
    dirs_scanned    INTEGER NOT NULL,
    files_scanned   INTEGER NOT NULL,
    error_count     INTEGER NOT NULL,
    result_count    INTEGER NOT NULL,
    matched_count   INTEGER NOT NULL,
    first_count     INTEGER NOT NULL,
    new_count       INTEGER NOT NULL,
    deleted_count   INTEGER NOT NULL,
    modified_count  INTEGER NOT NULL,
    unchanged_count INTEGER NOT NULL,
    canceled        INTEGER NOT NULL,
    compared_ids    TEXT NOT NULL,
    run_count       INTEGER NOT NULL DEFAULT 1,
    source          TEXT NOT NULL DEFAULT 'manual',
    task_id         INTEGER,
    task_name       TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS results (
    search_id   INTEGER NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    path        TEXT NOT NULL,
    name        TEXT NOT NULL,
    directory   TEXT NOT NULL,
    size        INTEGER NOT NULL,
    mtime       REAL NOT NULL,
    status      TEXT NOT NULL,
    present     INTEGER NOT NULL,
    is_dir      INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (search_id, path)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS favorite_folders (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    position    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS favorite_files (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    folder_id       INTEGER NOT NULL REFERENCES favorite_folders(id) ON DELETE CASCADE,
    filename        TEXT NOT NULL,
    original_path   TEXT NOT NULL,
    name            TEXT NOT NULL,
    size            INTEGER NOT NULL,
    mtime           REAL NOT NULL,
    added_at        TEXT NOT NULL,
    UNIQUE(folder_id, filename)
);

CREATE TABLE IF NOT EXISTS scheduled_tasks (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    source_search_id    INTEGER,
    root                TEXT NOT NULL,
    query               TEXT NOT NULL,
    match_mode          TEXT NOT NULL,
    case_sensitive      INTEGER NOT NULL,
    include_hidden      INTEGER NOT NULL,
    include_folders     INTEGER NOT NULL,
    folders_only        INTEGER NOT NULL DEFAULT 0,
    interval_minutes    INTEGER NOT NULL,
    enabled             INTEGER NOT NULL DEFAULT 1,
    created_at          TEXT NOT NULL,
    start_at            TEXT NOT NULL DEFAULT '',
    last_run_at         TEXT NOT NULL DEFAULT '',
    last_status         TEXT NOT NULL DEFAULT '',
    last_change_count   INTEGER NOT NULL DEFAULT 0,
    last_record_id      INTEGER,
    task_type               TEXT NOT NULL DEFAULT 'search',
    options_snapshot        TEXT NOT NULL DEFAULT '',
    template_fingerprint    TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS quiet_periods (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    start_minute    INTEGER NOT NULL,
    end_minute      INTEGER NOT NULL,
    enabled         INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS copy_tasks (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    name                TEXT NOT NULL,
    source              TEXT NOT NULL,
    destination         TEXT NOT NULL,
    mode                TEXT NOT NULL,
    filename_filters    TEXT NOT NULL DEFAULT '',
    suffix_filters      TEXT NOT NULL DEFAULT '',
    skip_hidden         INTEGER NOT NULL DEFAULT 0,
    schedule_enabled    INTEGER NOT NULL DEFAULT 0,
    interval_minutes    INTEGER NOT NULL DEFAULT 30,
    start_at            TEXT NOT NULL DEFAULT '',
    created_at          TEXT NOT NULL,
    last_run_at         TEXT NOT NULL DEFAULT '',
    last_status         TEXT NOT NULL DEFAULT '',
    last_copied         INTEGER NOT NULL DEFAULT 0,
    last_failed         INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS copy_runs (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id             INTEGER,
    task_name           TEXT NOT NULL DEFAULT '',
    source              TEXT NOT NULL,
    destination         TEXT NOT NULL,
    mode                TEXT NOT NULL,
    filename_filters    TEXT NOT NULL DEFAULT '',
    suffix_filters      TEXT NOT NULL DEFAULT '',
    started_at          TEXT NOT NULL,
    finished_at         TEXT NOT NULL,
    status              TEXT NOT NULL,
    copied_count        INTEGER NOT NULL DEFAULT 0,
    skipped_count       INTEGER NOT NULL DEFAULT 0,
    failed_count        INTEGER NOT NULL DEFAULT 0,
    total_files         INTEGER NOT NULL DEFAULT 0,
    total_bytes         INTEGER NOT NULL DEFAULT 0,
    copied_bytes        INTEGER NOT NULL DEFAULT 0,
    message             TEXT NOT NULL DEFAULT '',
    run_source          TEXT NOT NULL DEFAULT 'manual',
    run_task_id         INTEGER
);

CREATE INDEX IF NOT EXISTS idx_copy_runs_time
    ON copy_runs(finished_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS scheduled_task_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id         INTEGER,
    task_query      TEXT NOT NULL,
    task_root       TEXT NOT NULL,
    run_at          TEXT NOT NULL,
    status          TEXT NOT NULL,
    change_count    INTEGER NOT NULL DEFAULT 0,
    new_count       INTEGER NOT NULL DEFAULT 0,
    deleted_count   INTEGER NOT NULL DEFAULT 0,
    modified_count  INTEGER NOT NULL DEFAULT 0,
    result_count    INTEGER NOT NULL DEFAULT 0,
    record_id       INTEGER,
    task_type       TEXT NOT NULL DEFAULT 'search',
    snapshot_id     INTEGER,
    options_snapshot TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_searches_started
    ON searches(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_searches_source
    ON searches(source, id DESC);
CREATE INDEX IF NOT EXISTS idx_results_search
    ON results(search_id, present, status);
CREATE INDEX IF NOT EXISTS idx_favorite_files_folder
    ON favorite_files(folder_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_scheduled_tasks_enabled
    ON scheduled_tasks(enabled, id);
CREATE INDEX IF NOT EXISTS idx_scheduled_task_runs_time
    ON scheduled_task_runs(run_at DESC, id DESC);
"""

# Columns added after the first released schema.  They are created by
# ``initialize`` for new databases and by ``_migrate`` for existing ones.
_MIGRATIONS: tuple[tuple[str, str, str], ...] = (
    ("searches", "include_folders", "INTEGER NOT NULL DEFAULT 0"),
    ("searches", "folders_only", "INTEGER NOT NULL DEFAULT 0"),
    ("searches", "run_count", "INTEGER NOT NULL DEFAULT 1"),
    # 来源：手动搜索 / 定时任务。旧记录迁移时统一补 'manual'。
    ("searches", "source", "TEXT NOT NULL DEFAULT 'manual'"),
    ("searches", "task_id", "INTEGER"),
    ("searches", "task_name", "TEXT NOT NULL DEFAULT ''"),
    ("results", "is_dir", "INTEGER NOT NULL DEFAULT 0"),
    ("scheduled_tasks", "start_at", "TEXT NOT NULL DEFAULT ''"),
    ("scheduled_tasks", "task_type", "TEXT NOT NULL DEFAULT 'search'"),
    ("scheduled_tasks", "options_snapshot", "TEXT NOT NULL DEFAULT ''"),
    ("scheduled_tasks", "template_fingerprint", "TEXT NOT NULL DEFAULT ''"),
    ("copy_tasks", "schedule_enabled", "INTEGER NOT NULL DEFAULT 0"),
    ("copy_tasks", "interval_minutes", "INTEGER NOT NULL DEFAULT 30"),
    ("copy_tasks", "start_at", "TEXT NOT NULL DEFAULT ''"),
    ("copy_runs", "run_source", "TEXT NOT NULL DEFAULT 'manual'"),
    ("copy_runs", "run_task_id", "INTEGER"),
    ("scheduled_task_runs", "task_type", "TEXT NOT NULL DEFAULT 'search'"),
    ("scheduled_task_runs", "snapshot_id", "INTEGER"),
    ("scheduled_task_runs", "options_snapshot", "TEXT NOT NULL DEFAULT ''"),
)

# ``source`` values.  Manual searches may be merged; schedule snapshots never
# are, so the record page can always show one row per task execution.
SOURCE_MANUAL = "manual"
SOURCE_SCHEDULE = "schedule"



@dataclass(frozen=True, slots=True)
class SearchRecordSummary:
    id: int
    root: str
    query: str
    match_mode: str
    case_sensitive: bool
    include_hidden: bool
    include_folders: bool
    folders_only: bool
    started_at: str
    finished_at: str
    duration_ms: int
    dirs_scanned: int
    files_scanned: int
    error_count: int
    result_count: int
    matched_count: int
    first_count: int
    new_count: int
    deleted_count: int
    modified_count: int
    unchanged_count: int
    canceled: bool
    compared_ids: tuple[int, ...]
    run_count: int = 1
    source: str = SOURCE_MANUAL
    task_id: int | None = None
    task_name: str = ""

    @property
    def changed_count(self) -> int:
        return self.new_count + self.deleted_count + self.modified_count

    @property
    def is_schedule(self) -> bool:
        return self.source == SOURCE_SCHEDULE

    @property
    def source_label(self) -> str:
        return "定时任务" if self.is_schedule else "手动搜索"


@dataclass(frozen=True, slots=True)
class HistoryTemplateRecord:
    """One selectable template built from search or copy history.

    ``fingerprint`` is the normalized identity of the parameters (folder,
    keyword, matching options / copy filters).  It stays stable when the source
    record is deleted, so a scheduled task can be re-bound by fingerprint.
    """

    task_type: str
    fingerprint: str
    title: str
    root: str
    term: str
    match_mode: str
    case_sensitive: bool
    include_hidden: bool
    include_folders: bool
    folders_only: bool
    options_snapshot: str
    source_id: int | None
    last_at: str

    def search_options(self) -> SearchOptions:
        return SearchOptions(
            root=self.root,
            term=self.term,
            match_mode=self.match_mode,
            case_sensitive=self.case_sensitive,
            include_hidden=self.include_hidden,
            include_folders=self.include_folders,
            folders_only=self.folders_only,
        )


def search_template_fingerprint(options: SearchOptions) -> str:
    """Stable identity of a search template (no ids, no timestamps)."""

    return "v1:" + "|".join(
        (
            path_key(normalize_root_path(options.root)),
            query_key(
                normalize_query(options.term, options.match_mode),
                options.case_sensitive,
            ),
            options.match_mode,
            str(int(options.case_sensitive)),
            str(int(options.include_hidden)),
            str(int(options.include_folders)),
            str(int(options.folders_only)),
        )
    )


def _folder_pair_label(source: str, destination: str) -> str:
    def name(value: str) -> str:
        return Path(value.rstrip("\\/")).name or value

    return f"{name(source)} → {name(destination)}"


def copy_template_fingerprint(options: CopyOptions) -> str:
    return "v1:" + "|".join(
        (
            path_key(normalize_root_path(options.source)),
            path_key(normalize_root_path(options.destination)),
            options.mode,
            "|".join(sorted(options.filename_filters)),
            "|".join(sorted(options.suffix_filters)),
            str(int(options.skip_hidden)),
        )
    )


@dataclass(frozen=True, slots=True)
class FavoriteFolderRecord:
    id: int
    name: str
    position: int
    created_at: str
    file_count: int = 0


@dataclass(frozen=True, slots=True)
class FavoriteFileRecord:
    id: int
    folder_id: int
    folder_name: str
    filename: str
    original_path: str
    name: str
    size: int
    mtime: float
    added_at: str


@dataclass(frozen=True, slots=True)
class ScheduledTaskRecord:
    """A repeating search associated with one history record.

    ``source_search_id`` is a weak reference kept only for the UI: the history
    record may be deleted (``ON DELETE SET NULL``).  What the task really runs
    is ``options_snapshot``; the baseline is resolved at run time from
    ``template_fingerprint`` and falls back to the newest matching record.
    """

    id: int
    source_search_id: int | None
    root: str
    query: str
    match_mode: str
    case_sensitive: bool
    include_hidden: bool
    include_folders: bool
    folders_only: bool
    interval_minutes: int
    enabled: bool
    created_at: str
    last_run_at: str
    last_status: str
    last_change_count: int
    last_record_id: int | None
    start_at: str = ""
    task_type: str = "search"
    options_snapshot: str = ""
    template_fingerprint: str = ""

    def options(self) -> SearchOptions:
        return SearchOptions(
            root=self.root,
            term=self.query,
            match_mode=self.match_mode,
            case_sensitive=self.case_sensitive,
            include_hidden=self.include_hidden,
            include_folders=self.include_folders,
            folders_only=self.folders_only,
        )


@dataclass(frozen=True, slots=True)
class QuietPeriodRecord:
    """One daily do-not-disturb window; end may be before start."""

    id: int
    start_minute: int
    end_minute: int
    enabled: bool
    created_at: str


@dataclass(frozen=True, slots=True)
class CopyTaskRecord:
    """A saved copy configuration shown in the file-copy tab."""

    id: int
    name: str
    source: str
    destination: str
    mode: str
    filename_filters: tuple[str, ...]
    suffix_filters: tuple[str, ...]
    skip_hidden: bool
    created_at: str
    last_run_at: str
    last_status: str
    last_copied: int
    last_failed: int
    schedule_enabled: bool = False
    interval_minutes: int = 30
    start_at: str = ""

    def options(self) -> CopyOptions:
        return CopyOptions(
            source=self.source,
            destination=self.destination,
            mode=self.mode,
            filename_filters=self.filename_filters,
            suffix_filters=self.suffix_filters,
            skip_hidden=self.skip_hidden,
        )


@dataclass(frozen=True, slots=True)
class CopyRunRecord:
    """One completed copy run, retained for the copy history table."""

    id: int
    task_id: int | None
    task_name: str
    source: str
    destination: str
    mode: str
    filename_filters: tuple[str, ...]
    suffix_filters: tuple[str, ...]
    started_at: str
    finished_at: str
    status: str
    copied_count: int
    skipped_count: int
    failed_count: int
    total_files: int
    total_bytes: int
    copied_bytes: int
    message: str
    run_source: str = SOURCE_MANUAL

    @property
    def is_schedule(self) -> bool:
        return self.run_source == SOURCE_SCHEDULE

    @property
    def source_label(self) -> str:
        return "定时任务" if self.is_schedule else "手动复制"

    @property
    def result_text(self) -> str:
        return (
            f"成功 {self.copied_count} · 跳过 {self.skipped_count} · "
            f"失败 {self.failed_count}"
        )


@dataclass(frozen=True, slots=True)
class ScheduledTaskRunRecord:
    """One execution of a scheduled task, shown in the task-history tab."""

    id: int
    task_id: int | None
    task_query: str
    task_root: str
    run_at: str
    status: str
    change_count: int
    new_count: int
    deleted_count: int
    modified_count: int
    result_count: int
    record_id: int | None
    task_type: str = "search"
    snapshot_id: int | None = None
    options_snapshot: str = ""


class DataDirectoryUnavailableError(OSError):
    """No writable data directory exists on the system drive."""


def _profile_data_directory() -> Path:
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        return Path(appdata) / "FileSearcher"
    return Path.home() / "AppData" / "Roaming" / "FileSearcher"


def _local_data_directory() -> Path:
    local_appdata = os.environ.get("LOCALAPPDATA", "").strip()
    if local_appdata:
        return Path(local_appdata) / "FileSearcher"
    return Path.home() / "AppData" / "Local" / "FileSearcher"


def _public_data_directory() -> Path:
    public = os.environ.get("PUBLIC", "").strip()
    base = Path(public) if public else Path("C:/Users/Public")
    return base / "Documents" / "FileSearcher"


def _is_system_drive(path: Path) -> bool:
    """Return True when *path* lives on the C: system drive."""

    try:
        return path.drive.upper() == "C:"
    except (AttributeError, OSError):
        return False


def is_writable_directory(path: str | os.PathLike[str]) -> bool:
    """Return whether *path* can be created and written to by this process.

    Some managed Windows machines deny write access to the user profile for
    unsigned programs while still allowing reads.  A plain ``mkdir`` check is
    not enough there, so we also create and remove a tiny probe file.
    """

    directory = Path(path)
    probe = directory / f".write-test-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with open(probe, "w", encoding="utf-8") as handle:
            handle.write("ok")
        probe.unlink()
        return True
    except OSError:
        try:
            probe.unlink()
        except OSError:
            pass
        return False


def data_directory_candidates() -> list[Path]:
    """Return the C-drive locations that may hold the database.

    The roaming profile comes first so existing history keeps working.  The
    program folder and other drives are deliberately absent: a single-file
    build must never create ``data`` or ``runtime`` next to the executable, and
    a policy that blocks writes from a D: executable to C: would otherwise
    leave the database on a drive the user did not expect.
    """

    candidates = [
        _profile_data_directory(),
        _local_data_directory(),
        _public_data_directory(),
        Path(tempfile.gettempdir()) / "FileSearcher",
    ]
    unique: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        try:
            key = os.path.normcase(os.path.abspath(candidate))
        except OSError:
            continue
        if key in seen:
            continue
        seen.add(key)
        if _is_system_drive(candidate):
            unique.append(candidate)
    return unique


def default_data_directory() -> Path:
    """Pick a writable directory on the C: system drive.

    Data is never written next to the executable.  That keeps a portable
    single-file build clean and avoids permission problems caused by a
    locked-down program folder.
    """

    override = os.environ.get("FILE_SEARCHER_DATA_DIR", "").strip()
    if override:
        return Path(os.path.expanduser(override))

    candidates = data_directory_candidates()
    for candidate in candidates:
        if is_writable_directory(candidate):
            return candidate
    detail = "\n".join(str(path) for path in candidates)
    raise DataDirectoryUnavailableError(
        "无法在 C 盘创建可写的数据目录。请确认当前用户可以写入以下任一位置：\n"
        + detail
    )


def default_database_path() -> Path:
    return default_data_directory() / "history.db"


def default_favorites_directory() -> Path:
    """Default folder that stores copies of favorited files.

    The path is only a starting value; the user can point it anywhere they can
    write to.  It follows the writable data directory so a locked-down profile
    does not break the favorites feature.
    """

    return default_data_directory() / "Favorites"


def legacy_data_sources() -> list[Path]:
    """Known locations used by older builds, newest first."""

    sources: list[Path] = []
    if getattr(sys, "frozen", False):
        sources.append(Path(sys.executable).resolve().parent / "data")
    sources.extend(
        (
            _profile_data_directory(),
            _local_data_directory(),
            Path.cwd() / "data",
        )
    )
    unique: list[Path] = []
    seen: set[str] = set()
    for source in sources:
        try:
            key = os.path.normcase(os.path.abspath(source))
        except OSError:
            continue
        if key not in seen:
            seen.add(key)
            unique.append(source)
    return unique


def migrate_legacy_data(
    target_directory: str | os.PathLike[str],
    *,
    source_directory: str | os.PathLike[str] | None = None,
) -> None:
    """Copy history and favorites from an older location to *target*.

    Existing files in the target are never overwritten, and failures are
    ignored so a migration problem cannot prevent the application from
    starting.  Both WAL and SHM files are copied with the database so SQLite
    sees a consistent snapshot.
    """

    target = Path(target_directory)
    sources = (
        [Path(source_directory)] if source_directory else legacy_data_sources()
    )
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        return

    for source in sources:
        try:
            if source.resolve() == target.resolve():
                continue
        except OSError:
            continue
        if not source.is_dir():
            continue

        source_db = source / "history.db"
        target_db = target / "history.db"
        if source_db.is_file() and not target_db.exists():
            try:
                shutil.copy2(source_db, target_db)
                for suffix in ("-wal", "-shm"):
                    source_side = source / f"history.db{suffix}"
                    if source_side.is_file():
                        shutil.copy2(source_side, target / f"history.db{suffix}")
            except OSError:
                # A partially copied database is worse than none; remove it
                # and try the next source.
                for suffix in ("", "-wal", "-shm"):
                    try:
                        (target / f"history.db{suffix}").unlink()
                    except OSError:
                        pass
                continue

        source_favorites = source / "Favorites"
        target_favorites = target / "Favorites"
        if source_favorites.is_dir() and not target_favorites.exists():
            try:
                shutil.copytree(source_favorites, target_favorites)
            except OSError:
                continue

        if target_db.exists():
            # The newest usable database was found; older sources only add
            # favorites above.
            continue


def _is_permission_error(exc: BaseException) -> bool:
    if isinstance(exc, PermissionError):
        return True
    winerror = getattr(exc, "winerror", None)
    return winerror in (5, 32, 33)


def _database_access_message(path: Path, exc: BaseException) -> str:
    if _is_permission_error(exc):
        return (
            "无法访问历史数据库（拒绝访问）。\n\n"
            f"位置：{path}\n\n"
            "可能的原因：\n"
            "1. 另一个 FileSearcher 窗口正在占用数据库；\n"
            "2. 安全软件阻止了程序读取或写入该文件；\n"
            "3. 数据库文件位于不可写的目录。\n\n"
            "请关闭其他 FileSearcher 窗口后重试。程序不会请求管理员权限。"
        )
    return str(exc)


class DatabaseUnavailableError(RuntimeError):
    """The database exists but cannot be opened for writing."""

    def __init__(self, path: Path, detail: str) -> None:
        super().__init__(detail)
        self.path = path


def _looks_corrupt(exc: sqlite3.DatabaseError) -> bool:
    message = str(exc).lower()
    return any(
        marker in message
        for marker in ("malformed", "not a database", "database disk image")
    )


class HistoryDatabase:
    """Small repository for saved searches.

    Every public method opens its own connection.  That keeps the UI thread and
    the worker thread independent while WAL mode allows reading a freshly saved
    record immediately after a search ends.
    """

    def __init__(self, path: str | os.PathLike[str]) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.initialize()
        except DatabaseUnavailableError:
            raise
        except sqlite3.DatabaseError as exc:
            if not _looks_corrupt(exc):
                raise
            # A corrupt database would otherwise make the program unusable on
            # every start.  Keep it for inspection and create a fresh one.
            self._quarantine_corrupt_database()
            self.initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA temp_store = MEMORY")
        return connection

    def _quarantine_corrupt_database(self) -> None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for suffix in ("", "-wal", "-shm"):
            source = self.path.with_name(self.path.name + suffix)
            if not source.exists():
                continue
            destination = self.path.with_name(
                f"{self.path.name}{suffix}.corrupt-{stamp}"
            )
            try:
                source.replace(destination)
            except OSError:
                try:
                    source.unlink()
                except OSError:
                    pass

    def initialize(self) -> None:
        try:
            connection = self._connect()
        except (sqlite3.OperationalError, OSError) as exc:
            if isinstance(exc, sqlite3.OperationalError) and "unable to open database file" not in str(exc).lower():
                raise
            raise DatabaseUnavailableError(
                self.path, _database_access_message(self.path, exc)
            ) from exc
        try:
            try:
                try:
                    connection.execute("PRAGMA journal_mode = WAL")
                except sqlite3.OperationalError:
                    # Some network or security-filtered folders cannot create
                    # the -wal/-shm siblings.  The classic rollback journal is
                    # slower but keeps the application usable there.
                    connection.execute("PRAGMA journal_mode = DELETE")
                connection.execute("PRAGMA synchronous = NORMAL")
                # 老库可能缺少后加的列（如 searches.source），SCHEMA 里的
                # CREATE INDEX 会因此失败；先建表/建能建的索引，迁移补列后再补索引。
                for statement in SCHEMA.split(";"):
                    if "INDEX" in statement.upper():
                        continue
                    if statement.strip():
                        connection.execute(statement)
                self._migrate(connection)
                connection.executescript(SCHEMA)
                # This index uses a column that only exists after migration, so it
                # must be created afterwards to keep old databases upgradable.
                connection.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_searches_options2
                    ON searches(match_mode, case_sensitive, include_hidden,
                                include_folders, folders_only, id DESC)
                    """
                )
                connection.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_scheduled_tasks_fingerprint
                    ON scheduled_tasks(task_type, template_fingerprint)
                    """
                )
                connection.commit()
            except sqlite3.OperationalError as exc:
                if "unable to open database file" in str(exc).lower():
                    raise DatabaseUnavailableError(
                        self.path, _database_access_message(self.path, exc)
                    ) from exc
                raise
            except OSError as exc:
                raise DatabaseUnavailableError(
                    self.path, _database_access_message(self.path, exc)
                ) from exc
        finally:
            connection.close()

    def checkpoint(self) -> None:
        """Fold the WAL back into the main file.

        This runs when the window closes, so a user who opens ``history.db`` in
        an external viewer afterwards gets a single, self-contained file.
        """

        try:
            connection = self._connect()
        except (sqlite3.Error, OSError):
            return
        try:
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            connection.commit()
        except (sqlite3.Error, OSError):
            pass
        finally:
            connection.close()

    def backup_to(self, destination: str | os.PathLike[str]) -> Path:
        """Write a consistent copy of the database for external viewing."""

        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        source = self._connect()
        try:
            backup = sqlite3.connect(target)
            try:
                source.backup(backup)
                backup.commit()
            finally:
                backup.close()
        finally:
            source.close()
        return target

    @staticmethod
    def _migrate(connection: sqlite3.Connection) -> None:
        for table, column, declaration in _MIGRATIONS:
            existing = {
                row["name"]
                for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
            }
            if column not in existing:
                connection.execute(
                    f"ALTER TABLE {table} ADD COLUMN {column} {declaration}"
                )
        # 回填：老任务没有 task_type 时按“搜索任务”处理。
        connection.execute(
            """
            UPDATE scheduled_tasks
            SET task_type = 'search'
            WHERE task_type IS NULL OR task_type = ''
            """
        )
        # 回填：旧搜索/复制记录一律视为手动来源；定时任务快照显式标 schedule，
        # 合并逻辑与“记录”页来源筛选都依赖这个值。
        connection.execute(
            "UPDATE searches SET source = ? "
            "WHERE source IS NULL OR source NOT IN (?, ?)",
            (SOURCE_MANUAL, SOURCE_MANUAL, SOURCE_SCHEDULE),
        )
        connection.execute(
            "UPDATE copy_runs SET source = ? "
            "WHERE source IS NULL OR source NOT IN (?, ?)",
            (SOURCE_MANUAL, SOURCE_MANUAL, SOURCE_SCHEDULE),
        )
        # 回填：旧任务记录按任务类型补全，搜索快照同时回填到持久化的
        # snapshot_id / record_id 两个字段，保证两处页面引用同一条快照。
        connection.execute(
            """
            UPDATE scheduled_task_runs
            SET task_type = COALESCE(
                (SELECT t.task_type FROM scheduled_tasks t
                 WHERE t.id = scheduled_task_runs.task_id),
                'search'
            )
            WHERE task_type IS NULL OR task_type = ''
            """
        )
        connection.execute(
            """
            UPDATE scheduled_task_runs
            SET snapshot_id = record_id
            WHERE snapshot_id IS NULL AND record_id IS NOT NULL
            """
        )
        # 老任务的 source_search_id 改为弱引用：删除历史记录时置空，
        # 任务本身保留（参数快照 + 指纹才是真实身份）。
        rows = connection.execute(
            "SELECT id, source_search_id FROM scheduled_tasks"
        ).fetchall()
        for row in rows:
            linked = row["source_search_id"]
            if linked is None:
                continue
            exists = connection.execute(
                "SELECT 1 FROM searches WHERE id = ?", (int(linked),)
            ).fetchone()
            if exists is None:
                connection.execute(
                    "UPDATE scheduled_tasks SET source_search_id = NULL WHERE id = ?",
                    (int(row["id"]),),
                )

    def save_search(
        self,
        *,
        options: SearchOptions,
        started_at: str,
        finished_at: str,
        duration_ms: int,
        stats: ScanStats,
        rows: Sequence[ResultRow],
        compared_ids: Sequence[int],
        canceled: bool,
        merge_into: int | None = None,
        source: str = SOURCE_MANUAL,
        task_id: int | None = None,
        task_name: str = "",
    ) -> int:
        """Persist one search.

        When ``merge_into`` points at an existing record with the same folder
        and keyword, that record is updated in place instead of appending a new
        row.  The record id stays stable, so history stays one entry per
        (folder, keyword) pair while still keeping the newest snapshot.

        ``source`` is ``"manual"`` for a user search and ``"schedule"`` for a
        scheduled-task run.  A scheduled run is always stored as an independent
        snapshot: it never merges into an existing row and nothing may merge
        into it later, whatever the merge switch says.
        """

        source = SOURCE_SCHEDULE if source == SOURCE_SCHEDULE else SOURCE_MANUAL
        counts = count_statuses(rows)
        matched_count = sum(1 for row in rows if row.present)
        compared_text = ",".join(str(value) for value in compared_ids)
        root = normalize_root_path(options.root)

        connection = self._connect()
        try:
            with connection:
                if merge_into is not None and source == SOURCE_SCHEDULE:
                    # 定时任务执行结果必须作为独立快照保留。
                    merge_into = None
                if merge_into is not None:
                    target = connection.execute(
                        "SELECT source FROM searches WHERE id = ?",
                        (int(merge_into),),
                    ).fetchone()
                    if target is None or (
                        str(target["source"] or SOURCE_MANUAL) != SOURCE_MANUAL
                    ):
                        # 目标行已被删除，或它是一条定时任务快照；两种情况下
                        # 都不能覆盖，改为新增独立记录。
                        merge_into = None
                if merge_into is not None:
                    updated = connection.execute(
                        """
                        UPDATE searches SET
                            root = ?, query = ?, match_mode = ?,
                            case_sensitive = ?, include_hidden = ?,
                            include_folders = ?, folders_only = ?,
                            started_at = ?, finished_at = ?,
                            duration_ms = ?, dirs_scanned = ?, files_scanned = ?,
                            error_count = ?, result_count = ?, matched_count = ?,
                            first_count = ?, new_count = ?, deleted_count = ?,
                            modified_count = ?, unchanged_count = ?, canceled = ?,
                            compared_ids = ?, run_count = run_count + 1
                        WHERE id = ? AND source = ?
                        """,
                        (
                            root,
                            options.term.strip(),
                            options.match_mode,
                            int(options.case_sensitive),
                            int(options.include_hidden),
                            int(options.include_folders),
                            int(options.folders_only),
                            started_at,
                            finished_at,
                            max(0, int(duration_ms)),
                            int(stats.dirs_scanned),
                            int(stats.files_scanned),
                            int(stats.errors),
                            int(counts["total"]),
                            int(matched_count),
                            int(counts["first"]),
                            int(counts["new"]),
                            int(counts["deleted"]),
                            int(counts["modified"]),
                            int(counts["unchanged"]),
                            int(canceled),
                            compared_text,
                            int(merge_into),
                            SOURCE_MANUAL,
                        ),
                    )
                    if updated.rowcount == 0:
                        merge_into = None

                if merge_into is None:
                    cursor = connection.execute(
                        """
                        INSERT INTO searches (
                            root, query, match_mode, case_sensitive, include_hidden,
                            include_folders, folders_only, started_at,
                            finished_at, duration_ms,
                            dirs_scanned, files_scanned, error_count, result_count,
                            matched_count, first_count, new_count, deleted_count,
                            modified_count, unchanged_count, canceled, compared_ids,
                            run_count, source, task_id, task_name
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                        """,
                        (
                            root,
                            options.term.strip(),
                            options.match_mode,
                            int(options.case_sensitive),
                            int(options.include_hidden),
                            int(options.include_folders),
                            int(options.folders_only),
                            started_at,
                            finished_at,
                            max(0, int(duration_ms)),
                            int(stats.dirs_scanned),
                            int(stats.files_scanned),
                            int(stats.errors),
                            int(counts["total"]),
                            int(matched_count),
                            int(counts["first"]),
                            int(counts["new"]),
                            int(counts["deleted"]),
                            int(counts["modified"]),
                            int(counts["unchanged"]),
                            int(canceled),
                            compared_text,
                            source,
                            int(task_id) if task_id is not None else None,
                            (task_name or "").strip(),
                        ),
                    )
                    search_id = int(cursor.lastrowid)
                else:
                    search_id = int(merge_into)
                    connection.execute(
                        "DELETE FROM results WHERE search_id = ?", (search_id,)
                    )

                connection.executemany(
                    """
                    INSERT OR REPLACE INTO results (
                        search_id, position, path, name, directory, size, mtime,
                        status, present, is_dir
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        (
                            search_id,
                            position,
                            row.path,
                            row.name,
                            row.directory,
                            int(row.size),
                            float(row.mtime),
                            row.status.value,
                            int(row.present),
                            int(row.is_dir),
                        )
                        for position, row in enumerate(rows)
                    ),
                )
            return search_id
        finally:
            connection.close()

    def find_merge_target(self, options: SearchOptions) -> int | None:
        """Return the newest *manual* record with exactly this folder and keyword.

        Scheduled-task snapshots are excluded: merging a manual search into one
        would delete an execution snapshot the task history still points at.
        """

        current_root = path_key(normalize_root_path(options.root))
        target_query = query_key(
            normalize_query(options.term, options.match_mode), options.case_sensitive
        )
        connection = self._connect()
        try:
            candidate_rows = connection.execute(
                """
                SELECT id, root, query
                FROM searches
                WHERE canceled = 0
                  AND source = ?
                  AND match_mode = ?
                  AND case_sensitive = ?
                  AND include_hidden = ?
                  AND include_folders = ?
                  AND folders_only = ?
                ORDER BY id DESC
                LIMIT 100
                """,
                (
                    SOURCE_MANUAL,
                    options.match_mode,
                    int(options.case_sensitive),
                    int(options.include_hidden),
                    int(options.include_folders),
                    int(options.folders_only),
                ),
            ).fetchall()
            for row in candidate_rows:
                if path_key(row["root"]) != current_root:
                    continue
                if query_key(
                    normalize_query(row["query"], options.match_mode),
                    options.case_sensitive,
                ) != target_query:
                    continue
                return int(row["id"])
            return None
        finally:
            connection.close()

    def _source_clause(self, source: str | None, table: str = "searches") -> tuple[str, tuple]:
        """SQL fragment for the source filter (``manual`` / ``schedule``).

        ``copy_runs`` already uses ``source`` for the source *folder*, so its
        origin column is ``run_source``.
        """

        column = "run_source" if table == "copy_runs" else "source"
        clean = (source or "").strip().lower()
        if clean in (SOURCE_MANUAL, SOURCE_SCHEDULE):
            return f" AND {column} = ?", (clean,)
        return "", ()

    def list_searches(
        self, limit: int = 500, source: str | None = None
    ) -> list[SearchRecordSummary]:
        safe_limit = max(1, int(limit))
        clause, params = self._source_clause(source)
        connection = self._connect()
        try:
            rows = connection.execute(
                f"SELECT * FROM searches WHERE 1 = 1{clause} "
                "ORDER BY id DESC LIMIT ?",
                (*params, safe_limit),
            ).fetchall()
            return [self._row_to_summary(row) for row in rows]
        finally:
            connection.close()

    def count_searches(self, source: str | None = None) -> int:
        clause, params = self._source_clause(source)
        connection = self._connect()
        try:
            row = connection.execute(
                f"SELECT COUNT(*) AS count FROM searches WHERE 1 = 1{clause}",
                params,
            ).fetchone()
            return int(row["count"])
        finally:
            connection.close()

    def list_task_snapshots(self, task_id: int, limit: int = 200) -> list[SearchRecordSummary]:
        """Scheduled-task execution snapshots of one task, newest first."""

        safe_limit = max(1, int(limit))
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM searches WHERE source = ? AND task_id = ? "
                "ORDER BY id DESC LIMIT ?",
                (SOURCE_SCHEDULE, int(task_id), safe_limit),
            ).fetchall()
            return [self._row_to_summary(row) for row in rows]
        finally:
            connection.close()

    def get_search(
        self, search_id: int
    ) -> tuple[SearchRecordSummary, list[ResultRow]] | None:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM searches WHERE id = ?", (int(search_id),)
            ).fetchone()
            if row is None:
                return None
            result_rows = connection.execute(
                """
                SELECT path, name, directory, size, mtime, status, present, is_dir
                FROM results
                WHERE search_id = ?
                ORDER BY position ASC
                """,
                (int(search_id),),
            ).fetchall()
        finally:
            connection.close()

        results: list[ResultRow] = []
        for item in result_rows:
            try:
                status = RowStatus(item["status"])
            except ValueError:
                continue
            results.append(
                ResultRow(
                    path=item["path"],
                    name=item["name"],
                    directory=item["directory"],
                    size=int(item["size"]),
                    mtime=float(item["mtime"]),
                    status=status,
                    present=bool(item["present"]),
                    is_dir=bool(item["is_dir"]),
                )
            )
        return self._row_to_summary(row), results

    def delete_search(self, search_id: int) -> bool:
        connection = self._connect()
        try:
            with connection:
                cursor = connection.execute(
                    "DELETE FROM searches WHERE id = ?", (int(search_id),)
                )
                self._release_task_links(connection, [int(search_id)])
            return cursor.rowcount > 0
        finally:
            connection.close()

    def _release_task_links(
        self, connection: sqlite3.Connection, search_ids: Sequence[int]
    ) -> None:
        """把指向已被删除记录的弱引用置空（任务本身保留）。"""

        ids = [int(value) for value in search_ids]
        for start in range(0, len(ids), 400):
            chunk = ids[start : start + 400]
            placeholders = ",".join("?" for _ in chunk)
            connection.execute(
                f"UPDATE scheduled_tasks SET source_search_id = NULL "
                f"WHERE source_search_id IN ({placeholders})",
                chunk,
            )

    def delete_searches(self, search_ids: Sequence[int]) -> int:
        """Delete several records at once (used by grouped history items)."""

        ids = [int(value) for value in search_ids]
        if not ids:
            return 0
        connection = self._connect()
        try:
            with connection:
                removed = 0
                for start in range(0, len(ids), 400):
                    chunk = ids[start : start + 400]
                    placeholders = ",".join("?" for _ in chunk)
                    cursor = connection.execute(
                        f"DELETE FROM searches WHERE id IN ({placeholders})", chunk
                    )
                    removed += cursor.rowcount
                self._release_task_links(connection, ids)
            return removed
        finally:
            connection.close()

    def clear_all(self) -> int:
        connection = self._connect()
        try:
            row = connection.execute("SELECT COUNT(*) AS count FROM searches").fetchone()
            with connection:
                connection.execute("DELETE FROM searches")
                connection.execute(
                    "UPDATE scheduled_tasks SET source_search_id = NULL"
                )
            return int(row["count"])
        finally:
            connection.close()

    def find_baselines(
        self, options: SearchOptions, *, baseline_search_id: int | None = None
    ) -> BaselineBundle:
        """Find the newest applicable previous search for each folder.

        A previous record is applicable when its query and matching options are
        identical and its root is the current root or a folder inside it.  For
        overlapping history roots only the newest record per root is used.
        Files are merged newest-first, so the most recent observation of a path
        wins when several nested searches contain the same file.

        When ``baseline_search_id`` is given, only that exact history record is
        used.  Scheduled tasks rely on this so a task is bound to one specific
        search history instead of silently picking a newer unrelated run.
        """

        if baseline_search_id is not None:
            return self._find_exact_baseline(options, int(baseline_search_id))

        current_root = normalize_root_path(options.root)
        target_query = query_key(
            normalize_query(options.term, options.match_mode), options.case_sensitive
        )
        connection = self._connect()
        try:
            candidate_rows = connection.execute(
                """
                SELECT id, root, query, started_at, result_count
                FROM searches
                WHERE canceled = 0
                  AND match_mode = ?
                  AND case_sensitive = ?
                  AND include_hidden = ?
                  AND include_folders = ?
                  AND folders_only = ?
                ORDER BY id DESC
                """,
                (
                    options.match_mode,
                    int(options.case_sensitive),
                    int(options.include_hidden),
                    int(options.include_folders),
                    int(options.folders_only),
                ),
            ).fetchall()

            chosen: list[sqlite3.Row] = []
            chosen_roots: set[str] = set()
            for row in candidate_rows:
                if query_key(
                    normalize_query(row["query"], options.match_mode),
                    options.case_sensitive,
                ) != target_query:
                    continue
                previous_root = row["root"]
                if not is_same_or_within(current_root, previous_root):
                    continue
                root_key = path_key(previous_root)
                if root_key in chosen_roots:
                    continue
                chosen_roots.add(root_key)
                chosen.append(row)
                if len(chosen) >= 200:
                    break

            if not chosen:
                return BaselineBundle()

            records = [
                BaselineRecord(
                    id=int(row["id"]),
                    root=row["root"],
                    started_at=row["started_at"],
                    result_count=int(row["result_count"]),
                )
                for row in chosen
            ]

            files: dict[str, BaselineFile] = {}
            # Query in chunks to stay below SQLite's variable limit.  IDs are
            # already newest-first, so the first observation of a path wins.
            chosen_ids = [int(row["id"]) for row in chosen]
            for start in range(0, len(chosen_ids), 400):
                chunk = chosen_ids[start : start + 400]
                placeholders = ",".join("?" for _ in chunk)
                result_rows = connection.execute(
                    f"""
                    SELECT search_id, path, name, directory, size, mtime, is_dir
                    FROM results
                    WHERE search_id IN ({placeholders})
                      AND present = 1
                      AND status <> 'deleted'
                    ORDER BY search_id DESC
                    """,
                    chunk,
                ).fetchall()
                for item in result_rows:
                    path = item["path"]
                    if not is_same_or_within(current_root, path):
                        continue
                    key = path_key(path)
                    if key in files:
                        continue
                    files[key] = BaselineFile(
                        path=path,
                        name=item["name"],
                        directory=item["directory"],
                        size=int(item["size"]),
                        mtime=float(item["mtime"]),
                        search_id=int(item["search_id"]),
                        is_dir=bool(item["is_dir"]),
                    )
            return BaselineBundle(records=records, files=files)
        finally:
            connection.close()

    def _find_exact_baseline(
        self, options: SearchOptions, search_id: int
    ) -> BaselineBundle:
        current_root = normalize_root_path(options.root)
        connection = self._connect()
        try:
            row = connection.execute(
                """
                SELECT id, root, query, started_at, result_count, canceled,
                       match_mode, case_sensitive, include_hidden,
                       include_folders, folders_only
                FROM searches
                WHERE id = ?
                """,
                (int(search_id),),
            ).fetchone()
            if row is None or bool(row["canceled"]):
                return BaselineBundle()
            if (
                row["match_mode"] != options.match_mode
                or bool(row["case_sensitive"]) != bool(options.case_sensitive)
                or bool(row["include_hidden"]) != bool(options.include_hidden)
                or bool(row["include_folders"]) != bool(options.include_folders)
                or bool(row["folders_only"]) != bool(options.folders_only)
                or query_key(
                    normalize_query(row["query"], options.match_mode),
                    options.case_sensitive,
                )
                != query_key(
                    normalize_query(options.term, options.match_mode),
                    options.case_sensitive,
                )
                or not is_same_or_within(current_root, row["root"])
            ):
                return BaselineBundle()

            files: dict[str, BaselineFile] = {}
            result_rows = connection.execute(
                """
                SELECT search_id, path, name, directory, size, mtime, is_dir
                FROM results
                WHERE search_id = ?
                  AND present = 1
                  AND status <> 'deleted'
                """,
                (int(search_id),),
            ).fetchall()
            for item in result_rows:
                path = item["path"]
                if not is_same_or_within(current_root, path):
                    continue
                key = path_key(path)
                files[key] = BaselineFile(
                    path=path,
                    name=item["name"],
                    directory=item["directory"],
                    size=int(item["size"]),
                    mtime=float(item["mtime"]),
                    search_id=int(item["search_id"]),
                    is_dir=bool(item["is_dir"]),
                )
            record = BaselineRecord(
                id=int(row["id"]),
                root=row["root"],
                started_at=row["started_at"],
                result_count=int(row["result_count"]),
            )
            return BaselineBundle(records=[record], files=files)
        finally:
            connection.close()

    # -------------------------------------------------- history templates ---
    def list_history_templates(
        self, task_type: str, keyword: str = "", limit: int = 200
    ) -> list[HistoryTemplateRecord]:
        """按 task_type 查询可选作模板的历史（已按指纹去重，最新在前）。

        ``task_type`` 为 ``"search"``（搜索记录，目录+关键词+匹配选项）或
        ``"copy"``（复制记录，源/目标目录+方式+筛选）。

        搜索模板的最后一条 ``source_id`` 是新分组内最新一条 ``searches.id``；
        复制模板没有 ``searches`` 行，``source_id`` 为对应 ``copy_runs.id``。
        """

        kind = (task_type or "search").strip().lower()
        needle = (keyword or "").strip().casefold()
        safe_limit = max(1, int(limit))
        if kind == "search":
            return self._list_search_templates(needle, safe_limit)
        if kind == "copy":
            return self._list_copy_templates(needle, safe_limit)
        raise ValueError(f"未知的模板类型：{task_type}")

    def _list_search_templates(
        self, needle: str, limit: int
    ) -> list[HistoryTemplateRecord]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM searches WHERE canceled = 0 ORDER BY id DESC LIMIT 5000"
            ).fetchall()
            candidates = [self._row_to_summary(row) for row in rows]
        finally:
            connection.close()

        seen: set[str] = set()
        templates: list[HistoryTemplateRecord] = []
        for record in candidates:
            options = SearchOptions(
                root=record.root,
                term=record.query,
                match_mode=record.match_mode,
                case_sensitive=record.case_sensitive,
                include_hidden=record.include_hidden,
                include_folders=record.include_folders,
                folders_only=record.folders_only,
            )
            fingerprint = search_template_fingerprint(options)
            if fingerprint in seen:
                continue
            if needle and needle not in (
                f"{record.root}\n{record.query}"
            ).casefold():
                continue
            seen.add(fingerprint)
            templates.append(
                HistoryTemplateRecord(
                    task_type="search",
                    fingerprint=fingerprint,
                    title=record.query,
                    root=record.root,
                    term=record.query,
                    match_mode=record.match_mode,
                    case_sensitive=record.case_sensitive,
                    include_hidden=record.include_hidden,
                    include_folders=record.include_folders,
                    folders_only=record.folders_only,
                    options_snapshot=json.dumps(
                        {
                            "kind": "search",
                            "root": record.root,
                            "term": record.query,
                            "match_mode": record.match_mode,
                            "case_sensitive": record.case_sensitive,
                            "include_hidden": record.include_hidden,
                            "include_folders": record.include_folders,
                            "folders_only": record.folders_only,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    source_id=int(record.id),
                    last_at=record.started_at,
                )
            )
            if len(templates) >= limit:
                break
        return templates

    def _list_copy_templates(
        self, needle: str, limit: int
    ) -> list[HistoryTemplateRecord]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM copy_runs ORDER BY id DESC LIMIT 3000"
            ).fetchall()
            candidates = [self._row_to_copy_run(row) for row in rows]
        finally:
            connection.close()

        seen: set[str] = set()
        templates: list[HistoryTemplateRecord] = []
        for run in candidates:
            # A search task cannot consume a copy template; they only share
            # the dialog, so copy templates reuse the search fields for the
            # directory pair (root=source, term=destination).
            if needle and needle not in (
                f"{run.source}\n{run.destination}"
            ).casefold():
                continue
            options = CopyOptions(
                source=run.source,
                destination=run.destination,
                mode=run.mode,
                filename_filters=run.filename_filters,
                suffix_filters=run.suffix_filters,
                skip_hidden=False,
            )
            fingerprint = copy_template_fingerprint(options)
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            templates.append(
                HistoryTemplateRecord(
                    task_type="copy",
                    fingerprint=fingerprint,
                    title=_folder_pair_label(run.source, run.destination),
                    root=run.source,
                    term=run.destination,
                    match_mode=run.mode,
                    case_sensitive=False,
                    include_hidden=False,
                    include_folders=False,
                    folders_only=False,
                    options_snapshot=json.dumps(
                        {
                            "kind": "copy",
                            "source": run.source,
                            "destination": run.destination,
                            "mode": run.mode,
                            "filename_filters": list(run.filename_filters),
                            "suffix_filters": list(run.suffix_filters),
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    source_id=int(run.id),
                    last_at=run.started_at,
                )
            )
            if len(templates) >= limit:
                break
        return templates

    def find_latest_search_by_fingerprint(
        self, options: SearchOptions
    ) -> int | None:
        """按参数指纹找最新一条可用作 baseline 的搜索记录（不看 id）。"""

        target = search_template_fingerprint(options)
        connection = self._connect()
        try:
            rows = connection.execute(
                """
                SELECT id, root, query, match_mode, case_sensitive,
                       include_hidden, include_folders, folders_only
                FROM searches
                WHERE canceled = 0
                  AND match_mode = ?
                  AND case_sensitive = ?
                  AND include_hidden = ?
                  AND include_folders = ?
                  AND folders_only = ?
                ORDER BY id DESC
                LIMIT 500
                """,
                (
                    options.match_mode,
                    int(options.case_sensitive),
                    int(options.include_hidden),
                    int(options.include_folders),
                    int(options.folders_only),
                ),
            ).fetchall()
            for row in rows:
                candidate = SearchOptions(
                    root=row["root"],
                    term=row["query"],
                    match_mode=row["match_mode"],
                    case_sensitive=bool(row["case_sensitive"]),
                    include_hidden=bool(row["include_hidden"]),
                    include_folders=bool(row["include_folders"]),
                    folders_only=bool(row["folders_only"]),
                )
                if search_template_fingerprint(candidate) == target:
                    return int(row["id"])
            return None
        finally:
            connection.close()

    def resolve_task_baseline(self, task: ScheduledTaskRecord) -> int | None:
        """运行时解析 baseline：弱引用 → 指纹 → 最新匹配，全部失效返回 None。"""

        if task.source_search_id is not None:
            try:
                data = self.get_search(int(task.source_search_id))
            except Exception:
                data = None
            if data is not None:
                existing, _rows = data
                same = all(
                    (
                        path_key(normalize_root_path(existing.root))
                        == path_key(normalize_root_path(task.root)),
                        normalize_query(existing.query, existing.match_mode)
                        == normalize_query(task.query, task.match_mode),
                        existing.match_mode == task.match_mode,
                        existing.case_sensitive == task.case_sensitive,
                        existing.include_hidden == task.include_hidden,
                        existing.include_folders == task.include_folders,
                        existing.folders_only == task.folders_only,
                    )
                )
                if same:
                    return int(existing.id)
        return self.find_latest_search_by_fingerprint(task.options())

    def link_scheduled_task_record(
        self, task_id: int, record_id: int | None
    ) -> None:
        """只刷新界面显示的弱引用，不改变任务参数。"""

        connection = self._connect()
        try:
            with connection:
                connection.execute(
                    "UPDATE scheduled_tasks SET source_search_id = ?, "
                    "last_record_id = COALESCE(?, last_record_id) WHERE id = ?",
                    (
                        int(record_id) if record_id is not None else None,
                        int(record_id) if record_id is not None else None,
                        int(task_id),
                    ),
                )
        finally:
            connection.close()

    # ------------------------------------------------------- scheduled tasks ---
    def list_scheduled_tasks(self) -> list[ScheduledTaskRecord]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM scheduled_tasks ORDER BY id ASC"
            ).fetchall()
            return [self._row_to_scheduled_task(row) for row in rows]
        finally:
            connection.close()

    def get_scheduled_task(self, task_id: int) -> ScheduledTaskRecord | None:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM scheduled_tasks WHERE id = ?", (int(task_id),)
            ).fetchone()
            return self._row_to_scheduled_task(row) if row is not None else None
        finally:
            connection.close()

    def create_scheduled_task(
        self,
        options: SearchOptions,
        *,
        interval_minutes: int,
        source_search_id: int | None = None,
        start_at: str = "",
        enabled: bool = True,
        task_type: str = "search",
        options_snapshot: str = "",
        template_fingerprint: str = "",
    ) -> int:
        connection = self._connect()
        try:
            with connection:
                cursor = connection.execute(
                    """
                    INSERT INTO scheduled_tasks (
                        source_search_id, root, query, match_mode, case_sensitive,
                        include_hidden, include_folders, folders_only,
                        interval_minutes, enabled, created_at, start_at,
                        task_type, options_snapshot, template_fingerprint
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(source_search_id) if source_search_id is not None else None,
                        normalize_root_path(options.root),
                        options.term.strip(),
                        options.match_mode,
                        int(options.case_sensitive),
                        int(options.include_hidden),
                        int(options.include_folders),
                        int(options.folders_only),
                        max(1, int(interval_minutes)),
                        int(enabled),
                        now_iso(),
                        (start_at or "").strip(),
                        (task_type or "search").strip() or "search",
                        options_snapshot or "",
                        (template_fingerprint or "").strip(),
                    ),
                )
            return int(cursor.lastrowid)
        finally:
            connection.close()

    def update_scheduled_task(
        self,
        task_id: int,
        options: SearchOptions,
        *,
        interval_minutes: int,
        start_at: str = "",
        enabled: bool = True,
        source_search_id: int | None = None,
        task_type: str | None = None,
        options_snapshot: str | None = None,
        template_fingerprint: str | None = None,
    ) -> None:
        """Update a task definition.

        The caller decides whether the old history link still applies: changing
        the folder, keywords or matching options makes it stale, so the task
        starts comparing against the newest matching record instead.
        """

        connection = self._connect()
        try:
            with connection:
                connection.execute(
                    """
                    UPDATE scheduled_tasks SET
                        source_search_id = ?, root = ?, query = ?, match_mode = ?,
                        case_sensitive = ?, include_hidden = ?, include_folders = ?,
                        folders_only = ?, interval_minutes = ?, start_at = ?,
                        enabled = ?,
                        task_type = COALESCE(?, task_type),
                        options_snapshot = COALESCE(?, options_snapshot),
                        template_fingerprint = COALESCE(?, template_fingerprint)
                    WHERE id = ?
                    """,
                    (
                        int(source_search_id) if source_search_id is not None else None,
                        normalize_root_path(options.root),
                        options.term.strip(),
                        options.match_mode,
                        int(options.case_sensitive),
                        int(options.include_hidden),
                        int(options.include_folders),
                        int(options.folders_only),
                        max(1, int(interval_minutes)),
                        (start_at or "").strip(),
                        int(enabled),
                        (task_type or "").strip() or None,
                        options_snapshot,
                        (template_fingerprint or "").strip() or None,
                        int(task_id),
                    ),
                )
        finally:
            connection.close()

    def set_scheduled_task_start_at(self, task_id: int, start_at: str) -> None:
        connection = self._connect()
        try:
            with connection:
                connection.execute(
                    "UPDATE scheduled_tasks SET start_at = ? WHERE id = ?",
                    ((start_at or "").strip(), int(task_id)),
                )
        finally:
            connection.close()

    def set_scheduled_task_enabled(self, task_id: int, enabled: bool) -> None:
        connection = self._connect()
        try:
            with connection:
                connection.execute(
                    "UPDATE scheduled_tasks SET enabled = ? WHERE id = ?",
                    (int(enabled), int(task_id)),
                )
        finally:
            connection.close()

    def set_scheduled_task_interval(self, task_id: int, minutes: int) -> None:
        connection = self._connect()
        try:
            with connection:
                connection.execute(
                    "UPDATE scheduled_tasks SET interval_minutes = ? WHERE id = ?",
                    (max(1, int(minutes)), int(task_id)),
                )
        finally:
            connection.close()

    def mark_scheduled_task_run(
        self,
        task_id: int,
        *,
        run_at: str,
        status: str,
        change_count: int,
        record_id: int | None,
    ) -> None:
        connection = self._connect()
        try:
            with connection:
                if record_id is not None:
                    connection.execute(
                        """
                        UPDATE scheduled_tasks SET
                            last_run_at = ?, last_status = ?, last_change_count = ?,
                            last_record_id = ?, source_search_id = ?
                        WHERE id = ?
                        """,
                        (
                            run_at,
                            status,
                            int(change_count),
                            int(record_id),
                            int(record_id),
                            int(task_id),
                        ),
                    )
                else:
                    connection.execute(
                        """
                        UPDATE scheduled_tasks SET
                            last_run_at = ?, last_status = ?, last_change_count = ?,
                            last_record_id = ?
                        WHERE id = ?
                        """,
                        (
                            run_at,
                            status,
                            int(change_count),
                            None,
                            int(task_id),
                        ),
                    )
        finally:
            connection.close()

    def delete_scheduled_task(self, task_id: int) -> bool:
        connection = self._connect()
        try:
            with connection:
                cursor = connection.execute(
                    "DELETE FROM scheduled_tasks WHERE id = ?", (int(task_id),)
                )
            return cursor.rowcount > 0
        finally:
            connection.close()

    @staticmethod
    def _row_to_scheduled_task(row: sqlite3.Row) -> ScheduledTaskRecord:
        return ScheduledTaskRecord(
            id=int(row["id"]),
            source_search_id=(
                int(row["source_search_id"])
                if row["source_search_id"] is not None
                else None
            ),
            root=row["root"],
            query=row["query"],
            match_mode=row["match_mode"],
            case_sensitive=bool(row["case_sensitive"]),
            include_hidden=bool(row["include_hidden"]),
            include_folders=bool(row["include_folders"]),
            folders_only=bool(row["folders_only"]),
            interval_minutes=int(row["interval_minutes"]),
            enabled=bool(row["enabled"]),
            created_at=row["created_at"],
            last_run_at=row["last_run_at"],
            last_status=row["last_status"],
            last_change_count=int(row["last_change_count"]),
            last_record_id=(
                int(row["last_record_id"])
                if row["last_record_id"] is not None
                else None
            ),
            start_at=row["start_at"] or "",
            task_type=(
                (row["task_type"] or "search")
                if "task_type" in row.keys()
                else "search"
            ),
            options_snapshot=(
                (row["options_snapshot"] or "")
                if "options_snapshot" in row.keys()
                else ""
            ),
            template_fingerprint=(
                (row["template_fingerprint"] or "")
                if "template_fingerprint" in row.keys()
                else ""
            ),
        )

    def add_scheduled_task_run(
        self,
        task: ScheduledTaskRecord,
        *,
        run_at: str,
        status: str,
        change_count: int,
        new_count: int = 0,
        deleted_count: int = 0,
        modified_count: int = 0,
        result_count: int = 0,
        record_id: int | None = None,
        task_type: str | None = None,
        snapshot_id: int | None = None,
        options_snapshot: str = "",
    ) -> int:
        """Append one execution row to the task-history table.

        ``record_id`` / ``snapshot_id`` point at the independent search snapshot
        written for the same execution, so the task history and the search
        history reference exactly the same record instead of duplicating data.
        """

        kind = (task_type or getattr(task, "task_type", "search") or "search").strip()
        connection = self._connect()
        try:
            with connection:
                cursor = connection.execute(
                    """
                    INSERT INTO scheduled_task_runs (
                        task_id, task_query, task_root, run_at, status,
                        change_count, new_count, deleted_count, modified_count,
                        result_count, record_id, task_type, snapshot_id,
                        options_snapshot
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(task.id),
                        task.query,
                        task.root,
                        run_at,
                        status,
                        int(change_count),
                        int(new_count),
                        int(deleted_count),
                        int(modified_count),
                        int(result_count),
                        int(record_id) if record_id is not None else None,
                        kind or "search",
                        int(snapshot_id) if snapshot_id is not None else None,
                        options_snapshot or "",
                    ),
                )
            return int(cursor.lastrowid)
        finally:
            connection.close()

    def list_scheduled_task_runs(
        self, limit: int = 500
    ) -> list[ScheduledTaskRunRecord]:
        safe_limit = max(1, int(limit))
        connection = self._connect()
        try:
            rows = connection.execute(
                """
                SELECT * FROM scheduled_task_runs
                ORDER BY run_at DESC, id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
            return [self._row_to_scheduled_task_run(row) for row in rows]
        finally:
            connection.close()

    def delete_scheduled_task_run(self, run_id: int) -> bool:
        connection = self._connect()
        try:
            with connection:
                cursor = connection.execute(
                    "DELETE FROM scheduled_task_runs WHERE id = ?", (int(run_id),)
                )
            return cursor.rowcount > 0
        finally:
            connection.close()

    def clear_scheduled_task_runs(self) -> int:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM scheduled_task_runs"
            ).fetchone()
            with connection:
                connection.execute("DELETE FROM scheduled_task_runs")
            return int(row["count"])
        finally:
            connection.close()

    @staticmethod
    def _row_to_scheduled_task_run(row: sqlite3.Row) -> ScheduledTaskRunRecord:
        return ScheduledTaskRunRecord(
            id=int(row["id"]),
            task_id=(
                int(row["task_id"]) if row["task_id"] is not None else None
            ),
            task_query=row["task_query"],
            task_root=row["task_root"],
            run_at=row["run_at"],
            status=row["status"],
            change_count=int(row["change_count"]),
            new_count=int(row["new_count"]),
            deleted_count=int(row["deleted_count"]),
            modified_count=int(row["modified_count"]),
            result_count=int(row["result_count"]),
            record_id=(
                int(row["record_id"]) if row["record_id"] is not None else None
            ),
            task_type=(
                (row["task_type"] or "search")
                if "task_type" in row.keys()
                else "search"
            ),
            snapshot_id=(
                int(row["snapshot_id"])
                if "snapshot_id" in row.keys() and row["snapshot_id"] is not None
                else (
                    int(row["record_id"]) if row["record_id"] is not None else None
                )
            ),
            options_snapshot=(
                (row["options_snapshot"] or "")
                if "options_snapshot" in row.keys()
                else ""
            ),
        )

    # --------------------------------------------------------- quiet hours ---
    def list_quiet_periods(self) -> list[QuietPeriodRecord]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM quiet_periods ORDER BY start_minute ASC, id ASC"
            ).fetchall()
            return [self._row_to_quiet_period(row) for row in rows]
        finally:
            connection.close()

    def add_quiet_period(
        self, start_minute: int, end_minute: int, *, enabled: bool = True
    ) -> int:
        start = max(0, min(24 * 60 - 1, int(start_minute)))
        end = max(0, min(24 * 60 - 1, int(end_minute)))
        connection = self._connect()
        try:
            with connection:
                cursor = connection.execute(
                    """
                    INSERT INTO quiet_periods (
                        start_minute, end_minute, enabled, created_at
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (start, end, int(enabled), now_iso()),
                )
            return int(cursor.lastrowid)
        finally:
            connection.close()

    def delete_quiet_period(self, period_id: int) -> bool:
        connection = self._connect()
        try:
            with connection:
                cursor = connection.execute(
                    "DELETE FROM quiet_periods WHERE id = ?", (int(period_id),)
                )
            return cursor.rowcount > 0
        finally:
            connection.close()

    def set_quiet_period_enabled(self, period_id: int, enabled: bool) -> None:
        connection = self._connect()
        try:
            with connection:
                connection.execute(
                    "UPDATE quiet_periods SET enabled = ? WHERE id = ?",
                    (int(enabled), int(period_id)),
                )
        finally:
            connection.close()

    @staticmethod
    def _row_to_quiet_period(row: sqlite3.Row) -> QuietPeriodRecord:
        return QuietPeriodRecord(
            id=int(row["id"]),
            start_minute=int(row["start_minute"]),
            end_minute=int(row["end_minute"]),
            enabled=bool(row["enabled"]),
            created_at=row["created_at"],
        )

    # --------------------------------------------------------------- copy ---
    def list_copy_tasks(self) -> list[CopyTaskRecord]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM copy_tasks ORDER BY id ASC"
            ).fetchall()
            return [self._row_to_copy_task(row) for row in rows]
        finally:
            connection.close()

    def get_copy_task(self, task_id: int) -> CopyTaskRecord | None:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM copy_tasks WHERE id = ?", (int(task_id),)
            ).fetchone()
            return self._row_to_copy_task(row) if row is not None else None
        finally:
            connection.close()

    @staticmethod
    def _copy_task_name(name: str, options: CopyOptions) -> str:
        clean = " ".join((name or "").split()).strip()
        if clean:
            return clean
        return os.path.basename(options.source.rstrip("\\/")) or "未命名任务"

    def create_copy_task(
        self,
        name: str,
        options: CopyOptions,
        *,
        schedule_enabled: bool = False,
        interval_minutes: int = 30,
        start_at: str = "",
    ) -> int:
        connection = self._connect()
        try:
            with connection:
                cursor = connection.execute(
                    """
                    INSERT INTO copy_tasks (
                        name, source, destination, mode, filename_filters,
                        suffix_filters, skip_hidden, schedule_enabled,
                        interval_minutes, start_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self._copy_task_name(name, options),
                        normalize_root_path(options.source),
                        normalize_root_path(options.destination),
                        options.mode,
                        serialize_filters(options.filename_filters),
                        serialize_filters(options.suffix_filters),
                        int(options.skip_hidden),
                        int(schedule_enabled),
                        max(1, min(24 * 60, int(interval_minutes))),
                        (start_at or "").strip(),
                        now_iso(),
                    ),
                )
            return int(cursor.lastrowid)
        finally:
            connection.close()

    def update_copy_task(
        self,
        task_id: int,
        name: str,
        options: CopyOptions,
        *,
        schedule_enabled: bool = False,
        interval_minutes: int = 30,
        start_at: str = "",
    ) -> None:
        connection = self._connect()
        try:
            with connection:
                connection.execute(
                    """
                    UPDATE copy_tasks SET
                        name = ?, source = ?, destination = ?, mode = ?,
                        filename_filters = ?, suffix_filters = ?, skip_hidden = ?,
                        schedule_enabled = ?, interval_minutes = ?, start_at = ?
                    WHERE id = ?
                    """,
                    (
                        self._copy_task_name(name, options),
                        normalize_root_path(options.source),
                        normalize_root_path(options.destination),
                        options.mode,
                        serialize_filters(options.filename_filters),
                        serialize_filters(options.suffix_filters),
                        int(options.skip_hidden),
                        int(schedule_enabled),
                        max(1, min(24 * 60, int(interval_minutes))),
                        (start_at or "").strip(),
                        int(task_id),
                    ),
                )
        finally:
            connection.close()

    def delete_copy_task(self, task_id: int) -> bool:
        connection = self._connect()
        try:
            with connection:
                cursor = connection.execute(
                    "DELETE FROM copy_tasks WHERE id = ?", (int(task_id),)
                )
            return cursor.rowcount > 0
        finally:
            connection.close()

    def mark_copy_task_run(
        self,
        task_id: int,
        *,
        run_at: str,
        status: str,
        copied_count: int,
        failed_count: int,
    ) -> None:
        connection = self._connect()
        try:
            with connection:
                connection.execute(
                    """
                    UPDATE copy_tasks SET
                        last_run_at = ?, last_status = ?, last_copied = ?,
                        last_failed = ?
                    WHERE id = ?
                    """,
                    (
                        run_at,
                        status,
                        int(copied_count),
                        int(failed_count),
                        int(task_id),
                    ),
                )
        finally:
            connection.close()

    def add_copy_run(
        self,
        *,
        task_id: int | None,
        task_name: str,
        options: CopyOptions,
        started_at: str,
        finished_at: str,
        status: str,
        copied_count: int,
        skipped_count: int,
        failed_count: int,
        total_files: int,
        total_bytes: int,
        copied_bytes: int,
        message: str = "",
        source: str = SOURCE_MANUAL,
    ) -> int:
        clean_source = (
            SOURCE_SCHEDULE if source == SOURCE_SCHEDULE else SOURCE_MANUAL
        )
        connection = self._connect()
        try:
            with connection:
                cursor = connection.execute(
                    """
                    INSERT INTO copy_runs (
                        task_id, task_name, source, destination, mode,
                        filename_filters, suffix_filters, started_at, finished_at,
                        status, copied_count, skipped_count, failed_count,
                        total_files, total_bytes, copied_bytes, message,
                        run_source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(task_id) if task_id is not None else None,
                        task_name,
                        normalize_root_path(options.source),
                        normalize_root_path(options.destination),
                        options.mode,
                        serialize_filters(options.filename_filters),
                        serialize_filters(options.suffix_filters),
                        started_at,
                        finished_at,
                        status,
                        int(copied_count),
                        int(skipped_count),
                        int(failed_count),
                        int(total_files),
                        int(total_bytes),
                        int(copied_bytes),
                        message,
                        clean_source,
                    ),
                )
            return int(cursor.lastrowid)
        finally:
            connection.close()

    def add_copy_task_failure_run(
        self,
        task: CopyTaskRecord,
        *,
        run_at: str,
        message: str,
    ) -> int:
        """Record a failed scheduled copy so the copy history keeps every run."""

        return self.add_copy_run(
            task_id=task.id,
            task_name=task.name,
            options=task.options(),
            started_at=run_at,
            finished_at=run_at,
            status="failed",
            copied_count=0,
            skipped_count=0,
            failed_count=0,
            total_files=0,
            total_bytes=0,
            copied_bytes=0,
            message=message,
            source=SOURCE_SCHEDULE,
        )

    def list_copy_runs(
        self, limit: int = 300, source: str | None = None
    ) -> list[CopyRunRecord]:
        safe_limit = max(1, int(limit))
        clause, params = self._source_clause(source, "copy_runs")
        connection = self._connect()
        try:
            rows = connection.execute(
                f"""
                SELECT * FROM copy_runs
                WHERE 1 = 1{clause}
                ORDER BY finished_at DESC, id DESC
                LIMIT ?
                """,
                (*params, safe_limit),
            ).fetchall()
            return [self._row_to_copy_run(row) for row in rows]
        finally:
            connection.close()

    def delete_copy_run(self, run_id: int) -> bool:
        connection = self._connect()
        try:
            with connection:
                cursor = connection.execute(
                    "DELETE FROM copy_runs WHERE id = ?", (int(run_id),)
                )
            return cursor.rowcount > 0
        finally:
            connection.close()

    def clear_copy_runs(self) -> int:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM copy_runs"
            ).fetchone()
            with connection:
                connection.execute("DELETE FROM copy_runs")
            return int(row["count"])
        finally:
            connection.close()

    @staticmethod
    def _row_to_copy_task(row: sqlite3.Row) -> CopyTaskRecord:
        return CopyTaskRecord(
            id=int(row["id"]),
            name=row["name"],
            source=row["source"],
            destination=row["destination"],
            mode=row["mode"],
            filename_filters=deserialize_filters(row["filename_filters"]),
            suffix_filters=deserialize_filters(row["suffix_filters"]),
            skip_hidden=bool(row["skip_hidden"]),
            created_at=row["created_at"],
            last_run_at=row["last_run_at"],
            last_status=row["last_status"],
            last_copied=int(row["last_copied"]),
            last_failed=int(row["last_failed"]),
            schedule_enabled=bool(row["schedule_enabled"]),
            interval_minutes=int(row["interval_minutes"]),
            start_at=row["start_at"] or "",
        )

    @staticmethod
    def _row_to_copy_run(row: sqlite3.Row) -> CopyRunRecord:
        return CopyRunRecord(
            id=int(row["id"]),
            task_id=int(row["task_id"]) if row["task_id"] is not None else None,
            task_name=row["task_name"],
            source=row["source"],
            destination=row["destination"],
            mode=row["mode"],
            filename_filters=deserialize_filters(row["filename_filters"]),
            suffix_filters=deserialize_filters(row["suffix_filters"]),
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            status=row["status"],
            copied_count=int(row["copied_count"]),
            skipped_count=int(row["skipped_count"]),
            failed_count=int(row["failed_count"]),
            total_files=int(row["total_files"]),
            total_bytes=int(row["total_bytes"]),
            copied_bytes=int(row["copied_bytes"]),
            message=row["message"],
            run_source=(
                (row["run_source"] or SOURCE_MANUAL)
                if "run_source" in row.keys()
                else SOURCE_MANUAL
            ),
        )

    # ----------------------------------------------------------- favorites ---
    def list_favorite_folders(self) -> list[FavoriteFolderRecord]:
        connection = self._connect()
        try:
            rows = connection.execute(
                """
                SELECT f.id, f.name, f.position, f.created_at,
                       (SELECT COUNT(*) FROM favorite_files x WHERE x.folder_id = f.id)
                           AS file_count
                FROM favorite_folders f
                ORDER BY f.position ASC, f.name COLLATE NOCASE ASC
                """
            ).fetchall()
            return [
                FavoriteFolderRecord(
                    id=int(row["id"]),
                    name=row["name"],
                    position=int(row["position"]),
                    created_at=row["created_at"],
                    file_count=int(row["file_count"]),
                )
                for row in rows
            ]
        finally:
            connection.close()

    def create_favorite_folder(self, name: str) -> int:
        clean = " ".join(name.split()).strip()
        if not clean:
            raise ValueError("收藏夹名称不能为空。")
        connection = self._connect()
        try:
            with connection:
                row = connection.execute(
                    "SELECT COALESCE(MAX(position), 0) + 1 AS next FROM favorite_folders"
                ).fetchone()
                cursor = connection.execute(
                    "INSERT INTO favorite_folders (name, position, created_at) VALUES (?, ?, ?)",
                    (clean, int(row["next"]), now_iso()),
                )
            return int(cursor.lastrowid)
        finally:
            connection.close()

    def rename_favorite_folder(self, folder_id: int, name: str) -> None:
        connection = self._connect()
        try:
            with connection:
                connection.execute(
                    "UPDATE favorite_folders SET name = ? WHERE id = ?",
                    (name, int(folder_id)),
                )
        finally:
            connection.close()

    def delete_favorite_folder(self, folder_id: int) -> bool:
        connection = self._connect()
        try:
            with connection:
                cursor = connection.execute(
                    "DELETE FROM favorite_folders WHERE id = ?", (int(folder_id),)
                )
            return cursor.rowcount > 0
        finally:
            connection.close()

    def get_favorite_folder(self, folder_id: int) -> FavoriteFolderRecord | None:
        for folder in self.list_favorite_folders():
            if folder.id == int(folder_id):
                return folder
        return None

    def list_favorite_files(self, folder_id: int | None = None) -> list[FavoriteFileRecord]:
        connection = self._connect()
        try:
            if folder_id is None:
                rows = connection.execute(
                    """
                    SELECT x.*, f.name AS folder_name
                    FROM favorite_files x
                    JOIN favorite_folders f ON f.id = x.folder_id
                    ORDER BY x.id DESC
                    """
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT x.*, f.name AS folder_name
                    FROM favorite_files x
                    JOIN favorite_folders f ON f.id = x.folder_id
                    WHERE x.folder_id = ?
                    ORDER BY x.id DESC
                    """,
                    (int(folder_id),),
                ).fetchall()
            return [self._row_to_favorite_file(row) for row in rows]
        finally:
            connection.close()

    def add_favorite_file(
        self,
        *,
        folder_id: int,
        filename: str,
        original_path: str,
        size: int,
        mtime: float,
        added_at: str,
    ) -> int:
        connection = self._connect()
        try:
            with connection:
                cursor = connection.execute(
                    """
                    INSERT INTO favorite_files (
                        folder_id, filename, original_path, name, size, mtime, added_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(folder_id),
                        filename,
                        original_path,
                        os.path.basename(original_path) or filename,
                        int(size),
                        float(mtime),
                        added_at,
                    ),
                )
            return int(cursor.lastrowid)
        finally:
            connection.close()

    def update_favorite_filename(self, file_id: int, filename: str) -> None:
        connection = self._connect()
        try:
            with connection:
                connection.execute(
                    "UPDATE favorite_files SET filename = ? WHERE id = ?",
                    (filename, int(file_id)),
                )
        finally:
            connection.close()

    def delete_favorite_file(self, file_id: int) -> bool:
        connection = self._connect()
        try:
            with connection:
                cursor = connection.execute(
                    "DELETE FROM favorite_files WHERE id = ?", (int(file_id),)
                )
            return cursor.rowcount > 0
        finally:
            connection.close()

    @staticmethod
    def _row_to_favorite_file(row: sqlite3.Row) -> FavoriteFileRecord:
        return FavoriteFileRecord(
            id=int(row["id"]),
            folder_id=int(row["folder_id"]),
            folder_name=row["folder_name"],
            filename=row["filename"],
            original_path=row["original_path"],
            name=row["name"],
            size=int(row["size"]),
            mtime=float(row["mtime"]),
            added_at=row["added_at"],
        )

    @staticmethod
    def _row_to_summary(row: sqlite3.Row) -> SearchRecordSummary:
        compared_ids: list[int] = []
        for value in str(row["compared_ids"] or "").split(","):
            value = value.strip()
            if value.isdigit():
                compared_ids.append(int(value))
        return SearchRecordSummary(
            id=int(row["id"]),
            root=row["root"],
            query=row["query"],
            match_mode=row["match_mode"],
            case_sensitive=bool(row["case_sensitive"]),
            include_hidden=bool(row["include_hidden"]),
            include_folders=bool(row["include_folders"]),
            folders_only=bool(row["folders_only"]),
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            duration_ms=int(row["duration_ms"]),
            dirs_scanned=int(row["dirs_scanned"]),
            files_scanned=int(row["files_scanned"]),
            error_count=int(row["error_count"]),
            result_count=int(row["result_count"]),
            matched_count=int(row["matched_count"]),
            first_count=int(row["first_count"]),
            new_count=int(row["new_count"]),
            deleted_count=int(row["deleted_count"]),
            modified_count=int(row["modified_count"]),
            unchanged_count=int(row["unchanged_count"]),
            canceled=bool(row["canceled"]),
            compared_ids=tuple(compared_ids),
            run_count=int(row["run_count"] or 1),
            source=(
                (row["source"] or SOURCE_MANUAL)
                if "source" in row.keys()
                else SOURCE_MANUAL
            ),
            task_id=(
                int(row["task_id"])
                if "task_id" in row.keys() and row["task_id"] is not None
                else None
            ),
            task_name=(
                (row["task_name"] or "") if "task_name" in row.keys() else ""
            ),
        )
