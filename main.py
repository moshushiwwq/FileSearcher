"""Entry point for the PyQt6 file searcher."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import sqlite3
import sys
from pathlib import Path

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QFont
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication, QMessageBox

from file_searcher import __version__
from file_searcher.database import (
    DatabaseUnavailableError,
    default_database_path,
    migrate_legacy_data,
)
from file_searcher.main_window import MainWindow, build_app_icon
from file_searcher.splash import LaunchSplash
from file_searcher.styles import APP_STYLESHEET


def parse_arguments() -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(description="本地文件搜索与历史追踪工具")
    parser.add_argument("--data-dir", help="指定历史数据目录")
    parser.add_argument("--db", help="直接指定 SQLite 数据库文件路径")
    parser.add_argument(
        "--autostart",
        action="store_true",
        help="启动后隐藏到桌面托盘（由开机自启动项使用）",
    )
    parser.add_argument("--no-splash", action="store_true", help="跳过启动动画")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    return parser.parse_known_args()


def _instance_key(database_path: Path) -> str:
    digest = hashlib.sha1(
        str(database_path.parent).encode("utf-8", "surrogatepass")
    ).hexdigest()[:12]
    return f"FileSearcher-{digest}"


def _activate_running_instance(key: str) -> bool:
    """Tell an already running copy to show its window."""

    socket = QLocalSocket()
    socket.connectToServer(key)
    if not socket.waitForConnected(250):
        return False
    socket.write(b"show")
    socket.waitForBytesWritten(250)
    socket.disconnectFromServer()
    return True


def _create_instance_server(app: QApplication, key: str) -> QLocalServer | None:
    QLocalServer.removeServer(key)
    server = QLocalServer(app)
    if not server.listen(key):
        return None
    app._instance_server = server  # type: ignore[attr-defined]
    return server


def _enable_dpi_awareness() -> None:
    """Make the window scale correctly on 125%/150%/200% displays.

    A GUI-subsystem executable without an explicit DPI declaration is treated
    as DPI-unaware by Windows: the OS reports a 96-DPI screen and then scales
    the whole window, which makes controls look huge and pushes the right side
    off-screen.  Declaring per-monitor awareness before creating any window
    keeps the layout inside the real work area.
    """

    if not sys.platform.startswith("win"):
        return
    try:
        # PROCESS_PER_MONITOR_DPI_AWARE = 2 (Windows 8.1+)
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def main() -> int:
    args, remaining = parse_arguments()

    _enable_dpi_awareness()
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication([sys.argv[0], *remaining])
    app.setApplicationName("FileSearcher")
    app.setApplicationDisplayName("文件搜索")
    app.setOrganizationName("FileSearcher")
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 9))
    app.setWindowIcon(build_app_icon())
    app.setStyleSheet(APP_STYLESHEET)
    app.setQuitOnLastWindowClosed(False)

    database_path: Path | None = None
    try:
        if args.db:
            database_path = Path(args.db).expanduser()
        elif args.data_dir:
            database_path = Path(args.data_dir).expanduser() / "history.db"
        else:
            database_path = default_database_path()
            # Older single-file builds wrote ``data`` next to the executable.
            # Move that history to the C-drive profile directory once, without
            # ever creating a folder next to the exe again.
            migrate_legacy_data(database_path.parent)
        database_path.parent.mkdir(parents=True, exist_ok=True)
    except (DatabaseUnavailableError, sqlite3.Error, OSError) as exc:
        QMessageBox.critical(
            None,
            "无法准备历史数据",
            "程序无法在 C 盘创建或打开历史数据库。\n\n"
            f"错误：{exc}\n\n"
            "请确认当前用户可以写入用户目录；程序不会请求管理员权限。",
        )
        return 1

    instance_key = _instance_key(database_path)
    if _activate_running_instance(instance_key):
        # Another window is already running; bring it to the front instead of
        # opening a second database connection.
        return 0
    server = _create_instance_server(app, instance_key)

    splash: LaunchSplash | None = None
    try:
        # Build the window before showing the splash.  The previous version
        # created the UI while the animation timer was already running, which
        # made the animation visibly freeze on slower machines.
        window = MainWindow(database_path=database_path)
    except (DatabaseUnavailableError, sqlite3.Error, OSError) as exc:
        QMessageBox.critical(
            None,
            "无法打开历史数据",
            "程序无法打开或创建历史数据库。\n\n"
            f"位置：{database_path or '未知'}\n\n"
            f"错误：{exc}\n\n"
            "请确认没有多个 FileSearcher 窗口同时运行，并检查安全软件是否拦截了该文件。"
            "程序不会请求管理员权限。",
        )
        return 1

    if server is not None:
        def handle_connection() -> None:
            connection = server.nextPendingConnection()
            if connection is None:
                return
            # Show the window immediately; the second launch writes one small
            # message, but readyRead may already have fired before we connect.
            window.show_and_raise()
            connection.readyRead.connect(connection.readAll)
            connection.disconnected.connect(connection.deleteLater)

        server.newConnection.connect(handle_connection)

    if not args.autostart and not args.no_splash and not args.smoke_test:
        splash = LaunchSplash()

        def reveal_window() -> None:
            window.show()
            window.raise_()
            window.activateWindow()

        splash.finished.connect(reveal_window)
        splash.finished.connect(splash.deleteLater)
        splash.play()
        # Safety net: never leave the application invisible if the animation
        # is interrupted on a machine without compositing support.
        QTimer.singleShot(3500, lambda: window.isVisible() or reveal_window())
    elif args.autostart:
        window.start_hidden()
    else:
        window.show()

    app.setQuitOnLastWindowClosed(window.tray_icon is None)

    if args.smoke_test:
        QTimer.singleShot(900, app.quit)
    code = app.exec()
    # 在解释器退出前主动销毁窗口：交给 Python 在退出阶段回收时，Qt 会在
    # 进程收尾期间析构整个控件树，偶尔触发访问冲突（偶发崩溃退出）。
    window._really_quit = True
    window.close()
    window.deleteLater()
    app.processEvents()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
