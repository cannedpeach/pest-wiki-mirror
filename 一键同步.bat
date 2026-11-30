@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   PEST Wiki 镜像 - 本地一键同步
echo ============================================
echo.

REM 查找 python
where python >nul 2>&1
if errorlevel 1 (
    echo [错误] 没找到 Python，请先安装 Python 3 并加入 PATH。
    pause
    exit /b 1
)

python sync_local.py

echo.
echo ============================================
echo   结束。按任意键关闭窗口。
echo ============================================
pause >nul
