@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

echo [1/3] Installing build dependencies...
python -m pip install --disable-pip-version-check -r requirements-build.txt
if errorlevel 1 goto :failed

echo [2/3] Generating application icon...
python packaging\create_icon.py
if errorlevel 1 goto :failed

echo [3/3] Building FileSearcher.exe...
python -m PyInstaller --noconfirm --clean --onefile --windowed --name FileSearcher --icon "assets\file_searcher.ico" --version-file "packaging\version_info.txt" --exclude-module tkinter main.py
if errorlevel 1 goto :failed

echo.
echo Build finished: %~dp0dist\FileSearcher.exe
echo The exe is a single file and does not create data or runtime folders next to it.
echo History database: %%APPDATA%%\FileSearcher
exit /b 0

:failed
echo.
echo Build failed. See the messages above.
exit /b 1
