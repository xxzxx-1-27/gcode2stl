@echo off
cd /d "%~dp0"
where python >nul 2>nul
if %errorlevel%==0 (
    python -m gcode2stl.gui %*
) else (
    py -m gcode2stl.gui %*
)
if %errorlevel% neq 0 (
    echo.
    echo 启动失败，请确认已安装 Python 3.9+ 及 requirements.txt 中的依赖。
    pause
)
