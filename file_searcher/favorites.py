"""File-system side of the favorites feature.

Favorites are *copies*: the original files are never moved or deleted.  Every
copy lives below one storage root, in a folder named after its favorite
category.  The database only stores the category-relative filename, so moving
the whole storage root only requires moving the category folders and keeping
the same names.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Sequence

from .core import is_same_or_within, now_iso, path_key
from .database import (
    FavoriteFileRecord,
    FavoriteFolderRecord,
    HistoryDatabase,
    default_favorites_directory,
)

_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_INVALID_NAME_CHARS = set('<>:"/\\|?*')


class FavoritesError(Exception):
    """A user-facing favorites error."""


class FavoriteCancelled(FavoritesError):
    """The user cancelled a favorites copy run."""


# 收藏单个文件时的分块大小：1MB 一块，既能回报字节进度，也不会拖慢复制。
_COPY_CHUNK = 1024 * 1024


def _copy_with_progress(
    source: Path,
    target: Path,
    *,
    on_bytes=None,
    should_stop=None,
) -> None:
    """Copy *source* to *target*, reporting bytes and honouring cancellation."""

    try:
        with open(source, "rb") as reader, open(target, "wb") as writer:
            while True:
                if should_stop is not None and should_stop():
                    raise FavoriteCancelled("已取消收藏")
                chunk = reader.read(_COPY_CHUNK)
                if not chunk:
                    break
                writer.write(chunk)
                if on_bytes is not None:
                    on_bytes(len(chunk))
        shutil.copystat(source, target)
    except FavoriteCancelled:
        try:
            target.unlink()
        except OSError:
            pass
        raise
    except OSError:
        try:
            target.unlink()
        except OSError:
            pass
        raise


def sanitize_folder_name(raw: str) -> str:
    """Return a safe, non-empty category folder name."""

    name = " ".join(str(raw).split()).strip().strip(".")
    if not name:
        raise FavoritesError("收藏夹名称不能为空。")
    if any(character in _INVALID_NAME_CHARS for character in name):
        raise FavoritesError('收藏夹名称不能包含这些字符：< > : " / \\ | ? *')
    if any(ord(character) < 32 for character in name):
        raise FavoritesError("收藏夹名称不能包含控制字符。")
    if name.split(".")[0].upper() in _WINDOWS_RESERVED:
        raise FavoritesError("这个名称是 Windows 保留名称，请换一个。")
    if len(name) > 80:
        raise FavoritesError("收藏夹名称过长，请控制在 80 个字符以内。")
    return name


def unique_filename(directory: Path, filename: str) -> str:
    """Return a filename that does not exist inside *directory* yet."""

    stem, suffix = os.path.splitext(filename)
    candidate = filename
    counter = 1
    while (directory / candidate).exists():
        candidate = f"{stem} ({counter}){suffix}"
        counter += 1
    return candidate


class FavoritesManager:
    def __init__(
        self,
        database: HistoryDatabase,
        root: str | os.PathLike[str] | None = None,
    ) -> None:
        self.database = database
        self.root = (
            Path(os.path.expandvars(os.path.expanduser(str(root)))).resolve()
            if root
            else default_favorites_directory().resolve()
        )
        self.ensure_root()

    # ------------------------------------------------------------- storage ---
    def ensure_root(self) -> None:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise FavoritesError(f"无法创建收藏夹目录：\n{self.root}\n\n{exc}") from exc
        if not self.root.is_dir():
            raise FavoritesError(f"收藏夹路径不是文件夹：\n{self.root}")

    def folder_dir(self, folder: FavoriteFolderRecord) -> Path:
        return self.root / folder.name

    def file_path(self, favorite: FavoriteFileRecord) -> Path:
        return self.root / favorite.folder_name / favorite.filename

    def relative_file_path(self, favorite: FavoriteFileRecord) -> str:
        return str(Path(favorite.folder_name) / favorite.filename)

    # ------------------------------------------------------------- folders ---
    def list_folders(self) -> list[FavoriteFolderRecord]:
        folders = self.database.list_favorite_folders()
        for folder in folders:
            try:
                self.folder_dir(folder).mkdir(parents=True, exist_ok=True)
            except OSError:
                continue
        return folders

    def ensure_default_folder(self) -> FavoriteFolderRecord:
        self.ensure_root()
        folders = self.database.list_favorite_folders()
        if folders:
            # 只为已有记录补齐目录，不会用“默认收藏”去抢占空目录。
            return self.list_folders()[0]
        name = sanitize_folder_name("默认收藏")
        directory = self.root / name
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise FavoritesError(
                f"无法创建收藏夹目录：\n{directory}\n\n{exc}"
            ) from exc
        folder_id = self.database.create_favorite_folder(name)
        folder = self.database.get_favorite_folder(folder_id)
        if folder is None:  # pragma: no cover - defensive
            raise FavoritesError("收藏夹创建后无法读取。")
        return folder

    def create_folder(self, raw_name: str) -> FavoriteFolderRecord:
        name = sanitize_folder_name(raw_name)
        existing = {folder.name.casefold() for folder in self.database.list_favorite_folders()}
        if name.casefold() in existing:
            raise FavoritesError("已经存在同名的收藏夹。")
        directory = self.root / name
        if directory.exists():
            raise FavoritesError(f"收藏夹目录已存在：\n{directory}")
        try:
            directory.mkdir(parents=True)
        except OSError as exc:
            raise FavoritesError(f"无法创建收藏夹目录：\n{directory}\n\n{exc}") from exc
        try:
            folder_id = self.database.create_favorite_folder(name)
        except Exception:
            try:
                directory.rmdir()
            except OSError:
                pass
            raise
        folder = self.database.get_favorite_folder(folder_id)
        if folder is None:  # pragma: no cover - defensive
            raise FavoritesError("收藏夹创建后无法读取。")
        return folder

    def rename_folder(self, folder: FavoriteFolderRecord, raw_name: str) -> None:
        new_name = sanitize_folder_name(raw_name)
        if new_name == folder.name:
            return
        others = self.database.list_favorite_folders()
        if any(
            item.id != folder.id and item.name.casefold() == new_name.casefold()
            for item in others
        ):
            raise FavoritesError("已经存在同名的收藏夹。")

        old_dir = self.root / folder.name
        new_dir = self.root / new_name
        if new_dir.exists():
            raise FavoritesError(f"目标目录已存在：\n{new_dir}")
        renamed = False
        try:
            if old_dir.exists():
                old_dir.rename(new_dir)
                renamed = True
        except OSError as exc:
            raise FavoritesError(f"无法重命名收藏夹目录：\n{exc}") from exc
        try:
            self.database.rename_favorite_folder(folder.id, new_name)
        except Exception:
            if renamed:
                try:
                    new_dir.rename(old_dir)
                except OSError:
                    pass
            raise

    def delete_folder(self, folder: FavoriteFolderRecord) -> None:
        directory = self.folder_dir(folder)
        if directory.exists():
            try:
                shutil.rmtree(directory)
            except OSError as exc:
                raise FavoritesError(f"无法删除收藏夹目录：\n{directory}\n\n{exc}") from exc
        self.database.delete_favorite_folder(folder.id)

    # --------------------------------------------------------------- files ---
    def add_files(
        self,
        folder: FavoriteFolderRecord,
        paths: Sequence[str],
        *,
        progress=None,
        should_stop=None,
    ) -> tuple[list[FavoriteFileRecord], list[str], list[str]]:
        """Copy *paths* into *folder*.

        Returns ``(added, skipped, errors)``.  Already-favorited source paths
        are skipped instead of creating duplicate copies.

        ``progress`` 是可选的进度回调：每处理一个文件、每复制 1MB 都会收到
        一个字典（字段与复制任务一致），用于把收藏进度显示到“复制结果”。
        ``should_stop`` 返回 True 时抛出 :class:`FavoriteCancelled`。
        """

        directory = self.folder_dir(folder)
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise FavoritesError(f"无法创建收藏夹目录：\n{directory}\n\n{exc}") from exc

        existing_sources = {
            path_key(item.original_path)
            for item in self.database.list_favorite_files(folder.id)
        }
        added: list[FavoriteFileRecord] = []
        skipped: list[str] = []
        errors: list[str] = []

        total_files = len(paths)
        total_bytes = 0
        for raw_path in paths:
            try:
                total_bytes += int(os.path.getsize(raw_path))
            except OSError:
                continue
        counters = {"done_files": 0, "done_bytes": 0, "copied": 0, "skipped": 0, "failed": 0}

        def report(status: str, **extra) -> None:
            if progress is None:
                return
            payload = {
                "phase": "copying",
                "status": status,
                "total_files": total_files,
                "total_bytes": total_bytes,
                "done_files": counters["done_files"],
                "done_bytes": counters["done_bytes"],
                "copied": counters["copied"],
                "skipped": counters["skipped"],
                "failed": counters["failed"],
                "percent": (
                    counters["done_files"] / total_files * 100.0
                    if total_files
                    else 0.0
                ),
                "speed": 0.0,
            }
            payload.update(extra)
            try:
                progress(payload)
            except Exception:
                pass

        def finish_file(status: str, **extra) -> None:
            counters["done_files"] += 1
            if status in counters:
                counters[status] += 1
            report(status, **extra)

        for raw_path in paths:
            if should_stop is not None and should_stop():
                raise FavoriteCancelled("已取消收藏")
            source = Path(raw_path)
            if not source.is_file():
                errors.append(f"不是可复制的文件：{source}")
                finish_file("failed", source=str(source), target="", message="不是可复制的文件")
                continue
            try:
                size = int(source.stat().st_size)
            except OSError:
                size = 0
            if path_key(str(source)) in existing_sources:
                skipped.append(str(source))
                finish_file(
                    "skipped",
                    source=str(source),
                    target="",
                    message="已经收藏过",
                    file_size=size,
                    file_done=size,
                    file_percent=100.0,
                )
                continue
            filename = unique_filename(directory, source.name)
            target = directory / filename
            if should_stop is not None and should_stop():
                raise FavoriteCancelled("已取消收藏")
            copied_bytes = 0

            def on_bytes(chunk: int, _size: int = size) -> None:
                nonlocal copied_bytes
                copied_bytes += max(0, chunk)
                percent = (
                    min(100.0, copied_bytes / _size * 100.0) if _size else 100.0
                )
                report(
                    "copying",
                    source=str(source),
                    target=str(target),
                    message="",
                    file_size=_size,
                    file_done=copied_bytes,
                    file_percent=percent,
                )

            report(
                "copying",
                source=str(source),
                target=str(target),
                message="",
                file_size=size,
                file_done=0,
                file_percent=0.0,
            )
            try:
                _copy_with_progress(
                    source, target, on_bytes=on_bytes, should_stop=should_stop
                )
            except FavoriteCancelled:
                raise
            except OSError as exc:
                errors.append(f"{source.name}：{exc}")
                finish_file(
                    "failed",
                    source=str(source),
                    target=str(target),
                    message=str(exc),
                    file_size=size,
                    file_done=0,
                    file_percent=0.0,
                )
                continue
            counters["done_bytes"] += size
            try:
                stat = target.stat()
                file_id = self.database.add_favorite_file(
                    folder_id=folder.id,
                    filename=filename,
                    original_path=str(source.resolve()),
                    size=stat.st_size,
                    mtime=stat.st_mtime,
                    added_at=now_iso(),
                )
            except Exception as exc:
                try:
                    target.unlink()
                except OSError:
                    pass
                errors.append(f"{source.name}：{exc}")
                finish_file(
                    "failed",
                    source=str(source),
                    target=str(target),
                    message=str(exc),
                    file_size=size,
                    file_done=0,
                    file_percent=0.0,
                )
                continue
            existing_sources.add(path_key(str(source)))
            added.append(
                FavoriteFileRecord(
                    id=file_id,
                    folder_id=folder.id,
                    folder_name=folder.name,
                    filename=filename,
                    original_path=str(source.resolve()),
                    name=source.name,
                    size=int(stat.st_size),
                    mtime=float(stat.st_mtime),
                    added_at=now_iso(),
                )
            )
            finish_file(
                "copied",
                source=str(source),
                target=str(target),
                message="",
                file_size=size,
                file_done=size,
                file_percent=100.0,
            )
        return added, skipped, errors

    def remove_file(self, favorite: FavoriteFileRecord) -> None:
        target = self.file_path(favorite)
        try:
            if target.exists():
                target.unlink()
        except OSError as exc:
            raise FavoritesError(f"无法删除收藏文件：\n{target}\n\n{exc}") from exc
        self.database.delete_favorite_file(favorite.id)

    # ------------------------------------------------------------ location ---
    def change_root(self, new_root: str | os.PathLike[str]) -> None:
        """Move every favorite folder to *new_root* and adopt it."""

        old_root = self.root
        target_root = Path(os.path.expandvars(os.path.expanduser(str(new_root)))).resolve()
        try:
            if path_key(str(old_root)) == path_key(str(target_root)):
                return
        except (OSError, ValueError):
            pass
        if is_same_or_within(str(old_root), str(target_root)) or is_same_or_within(
            str(target_root), str(old_root)
        ):
            raise FavoritesError("新的收藏夹路径不能位于当前收藏夹内部，反过来也不行。")
        try:
            target_root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise FavoritesError(f"无法创建新的收藏夹目录：\n{target_root}\n\n{exc}") from exc

        folders = self.database.list_favorite_folders()
        moved: list[tuple[Path, Path]] = []
        try:
            for folder in folders:
                source_dir = old_root / folder.name
                destination_dir = target_root / folder.name
                if not source_dir.exists():
                    continue
                if not destination_dir.exists():
                    shutil.move(str(source_dir), str(destination_dir))
                    moved.append((source_dir, destination_dir))
                    continue
                # Merge into an existing directory with the same name, keeping
                # the stored filenames unique.
                records = {
                    item.filename: item
                    for item in self.database.list_favorite_files(folder.id)
                }
                for child in list(source_dir.iterdir()):
                    if not child.is_file():
                        continue
                    new_name = unique_filename(destination_dir, child.name)
                    shutil.move(str(child), str(destination_dir / new_name))
                    record = records.get(child.name)
                    if record is not None and new_name != child.name:
                        self.database.update_favorite_filename(record.id, new_name)
                try:
                    source_dir.rmdir()
                except OSError:
                    pass
        except OSError as exc:
            for original, destination in reversed(moved):
                try:
                    if destination.exists() and not original.exists():
                        shutil.move(str(destination), str(original))
                except OSError:
                    pass
            raise FavoritesError(
                "迁移收藏文件时出错，已尽力回滚未完成的移动。\n"
                f"错误：{exc}\n当前收藏夹路径仍为：{old_root}"
            ) from exc

        self.root = target_root
        self.ensure_root()

    def total_files(self) -> int:
        return sum(folder.file_count for folder in self.database.list_favorite_folders())

    def open_directory(self) -> Path:
        self.ensure_root()
        return self.root
