@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动 血弹 BLOOD BULLET ...
"C:\Users\j\.workbuddy\binaries\python\versions\3.13.12\python.exe" game.py
if errorlevel 1 pause
