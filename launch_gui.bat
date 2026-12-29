@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONPATH=%~dp0;%PYTHONPATH%"

where python >nul 2>nul
if %errorlevel%==0 (
    python -m gcode2stl.gui %*
) else (
    py -m gcode2stl.gui %*
)
set "RC=%errorlevel%"
if not "%RC%"=="0" (
    echo.
    echo 启动失败（退出码 %RC%），请确认已安装 Python 3.9+ 及 requirements.txt 中的依赖。
    pause
)
endlocal
