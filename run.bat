@echo off
cd /d "%~dp0"
setlocal

echo Starting Blood Bullet

if "%~1"=="check" goto :check

python -c "import pygame" >nul 2>nul
if not errorlevel 1 goto :use_python
py -c "import pygame" >nul 2>nul
if not errorlevel 1 goto :use_py

set "WBPY=%USERPROFILE%\.workbuddy\binaries\python\versions\3.13.12\python.exe"
if exist "%WBPY%" goto :use_wbpy

echo No Python with pygame found.
pause
exit /b 1

:use_python
python main.py
goto :end

:use_py
py main.py
goto :end

:use_wbpy
"%WBPY%" main.py
goto :end

:check
python -c "import pygame,sys;print(sys.version.split()[0],pygame.version.ver)"
pause
exit /b 0

:end
if errorlevel 1 pause
