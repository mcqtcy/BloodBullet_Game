@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动 血弹 BLOOD BULLET ...
where python >nul 2>nul
if %errorlevel%==0 (
    python game.py
) else (
    py game.py
)
if errorlevel 1 pause
