@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

echo [1/3] 安装打包依赖...
python -m pip install --disable-pip-version-check -r requirements-build.txt
if errorlevel 1 goto :failed

echo [2/3] 生成应用图标...
python packaging\create_icon.py
if errorlevel 1 goto :failed

echo [3/3] 打包 FileSearcher.exe...
python -m PyInstaller --noconfirm --clean --onefile --windowed --name FileSearcher --icon "assets\file_searcher.ico" --version-file "packaging\version_info.txt" --exclude-module tkinter main.py
if errorlevel 1 goto :failed

echo.
echo 打包完成：%~dp0dist\FileSearcher.exe
echo 单文件运行，不会在 exe 旁边创建 data 或 runtime 文件夹。
echo 历史数据库保存在 C 盘用户目录（%%APPDATA%%\FileSearcher）。
if exist "%USERPROFILE%\Desktop" (
    copy /y "%~dp0dist\FileSearcher.exe" "%USERPROFILE%\Desktop\FileSearcher.exe" >nul
    echo 已复制一份到桌面：%USERPROFILE%\Desktop\FileSearcher.exe
    echo 如果当前机器的安全策略限制 D 盘程序写 C 盘，请运行桌面上的副本。
)
exit /b 0

:failed
echo.
echo 打包失败，请查看上方错误信息。
exit /b 1
