@echo off
cd /d "%~dp0"
echo Starting Blood Bullet ...

rem Pick the first interpreter that actually has pygame installed.
rem Do not trust the bare "python" on PATH: it is often a stub or a clean install.
python -c "import pygame" >nul 2>nul
if not errorlevel 1 goto :use_python
py -c "import pygame" >nul 2>nul
if not errorlevel 1 goto :use_py

rem Fallback: the Python bundled with WorkBuddy (this machine has pygame there)
set "WBPY=%USERPROFILE%\.workbuddy\binaries\python\versions\3.13.12\python.exe"
if exist "%WBPY%" goto :use_wbpy

echo.
echo No Python with pygame found. Install it first:
echo     python -m pip install pygame-ce
echo.
pause
exit /b 1

:use_python
python game.py
goto :end

:use_py
py game.py
goto :end

:use_wbpy
"%WBPY%" game.py
goto :end

:end
if errorlevel 1 pause
