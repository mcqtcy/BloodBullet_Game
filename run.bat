@echo off
cd /d "%~dp0"
setlocal EnableDelayedExpansion

echo Starting Blood Bullet

if "%~1"=="check" goto :check

:findpy
set "PY="
if defined BLOOD_PY (
    if exist "%BLOOD_PY%" set "PY=%BLOOD_PY%"
    goto :findpy_done
)
for %%C in ("python.exe" "py.exe") do (
    if not defined PY (
        where %%C >nul 2>nul
        if not errorlevel 1 (
            "%%~C" -c "import pygame" >nul 2>nul
            if not errorlevel 1 set "PY=%%~C"
        )
    )
)
if not defined PY (
    for /d %%D in ("%USERPROFILE%\.workbuddy\binaries\python\versions\*") do (
        if not defined PY (
            if exist "%%D\python.exe" (
                "%%D\python.exe" -c "import pygame" >nul 2>nul
                if not errorlevel 1 set "PY=%%D\python.exe"
            )
        )
    )
)
if not defined PY (
    if exist "D:\Pythonproject\_pylibs" (
        set "OLD_PYTHONPATH=%PYTHONPATH%"
        set "PYTHONPATH=D:\Pythonproject\_pylibs;%PYTHONPATH%"
        python -c "import pygame" >nul 2>nul
        if not errorlevel 1 (
            set "PY=python"
        ) else (
            set "PYTHONPATH=%OLD_PYTHONPATH%"
        )
    )
)
:findpy_done
if not defined PY goto :nopy
"%PY%" src\main.py
goto :end

:check
call :findpy
echo Python with pygame: %PY%
if defined PY (
    "%PY%" -c "import pygame,sys;print(sys.version.split()[0],pygame.version.ver)"
) else (
    echo Not found. Install pygame or set BLOOD_PY=path\to\python.exe
)
pause
exit /b 0

:nopy
echo No Python with pygame found.
echo Please run: pip install pygame-ce
echo Or set BLOOD_PY=path\to\python.exe
pause
exit /b 1

:end
if errorlevel 1 pause
