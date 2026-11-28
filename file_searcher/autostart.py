"""Per-user start-up registration (no administrator rights required).

The entry is written to ``HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\
CurrentVersion\\Run``.  It only affects the current Windows account and can be
removed again from the same place, so the application never asks for elevated
permissions.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

APP_VALUE_NAME = "FileSearcher"
AUTOSTART_FLAG = "--autostart"

try:  # pragma: no cover - the import itself is platform dependent
    import winreg
except ImportError:  # pragma: no cover - non-Windows development machines
    winreg = None  # type: ignore[assignment]

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


class AutostartError(Exception):
    """A user-facing autostart error."""


def is_supported() -> bool:
    return winreg is not None and sys.platform.startswith("win")


def _launch_command() -> str:
    """Build a quoted command line that starts the app hidden in the tray."""

    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).resolve()
        # A single-file build unpacks its runtime below the current working
        # directory.  Explorer uses the program folder as the working
        # directory, but a Run-key entry may start in System32, so set it
        # explicitly.  ``start`` returns immediately and leaves no console
        # window attached to the application.
        return (
            f'cmd.exe /c start "" /d "{executable.parent}" '
            f'"{executable}" {AUTOSTART_FLAG}'
        )

    script = Path(__file__).resolve().parent.parent / "FileSearcher.pyw"
    interpreter = Path(sys.executable)
    pythonw = interpreter.with_name("pythonw.exe")
    if pythonw.is_file():
        interpreter = pythonw
    return f'"{interpreter}" "{script}" {AUTOSTART_FLAG}'


def current_command() -> str:
    if not is_supported():
        return ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _kind = winreg.QueryValueEx(key, APP_VALUE_NAME)
            return str(value)
    except FileNotFoundError:
        return ""
    except OSError as exc:
        raise AutostartError(f"无法读取开机启动设置：{exc}") from exc


def is_enabled() -> bool:
    if not is_supported():
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, APP_VALUE_NAME)
            return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise AutostartError(f"无法读取开机启动设置：{exc}") from exc


def enable() -> None:
    if not is_supported():
        raise AutostartError("当前系统不支持开机自启动。")
    try:
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, APP_VALUE_NAME, 0, winreg.REG_SZ, _launch_command())
    except OSError as exc:
        raise AutostartError(f"无法写入开机启动设置：{exc}") from exc


def disable() -> None:
    if not is_supported():
        raise AutostartError("当前系统不支持开机自启动。")
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            try:
                winreg.DeleteValue(key, APP_VALUE_NAME)
            except FileNotFoundError:
                pass
    except FileNotFoundError:
        return
    except OSError as exc:
        raise AutostartError(f"无法删除开机启动设置：{exc}") from exc


def status_text() -> str:
    if not is_supported():
        return "当前系统不支持开机自启动"
    if not is_enabled():
        return "开机自启动已关闭"
    command = current_command()
    if not os.path.isfile(_command_program(command)):
        return "已登记开机自启动，但程序路径已变化，请关闭后重新开启"
    return "开机自启动已开启（仅当前用户，无需管理员权限）"


def _command_program(command: str) -> str:
    text = command.strip()
    if not text:
        return ""
    # The frozen build uses ``cmd /c start "" /d "<folder>" "<exe>"``.
    if text.lower().startswith("cmd.exe"):
        match = re.search(r'/d\s+"([^"]+)"\s+"([^"]+)"', text, re.IGNORECASE)
        return match.group(2) if match else ""
    if text.startswith('"'):
        end = text.find('"', 1)
        return text[1:end] if end > 0 else ""
    return text.split(" ", 1)[0]
