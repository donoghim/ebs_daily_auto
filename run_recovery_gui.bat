@echo off
setlocal
if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" "%~dp0recovery_gui.py"
) else if exist "%~dp0venv\Scripts\python.exe" (
    "%~dp0venv\Scripts\python.exe" "%~dp0recovery_gui.py"
) else (
    python "%~dp0recovery_gui.py"
)
if errorlevel 1 pause
