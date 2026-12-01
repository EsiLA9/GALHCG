@echo off
setlocal
title GALHCG Frontend
pushd "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Missing .venv\Scripts\python.exe. Install the project environment first.
    pause
    popd
    exit /b 1
)
set "PYTHONPATH=%~dp0src"
rem UI and stdio default to the same isolated CodeGraph database.
echo Starting GALHCG frontend. Press Ctrl+C to stop.
".venv\Scripts\python.exe" -m project_preview ui %*
set "FRONTEND_EXIT=%errorlevel%"
popd
if not "%FRONTEND_EXIT%"=="0" pause
exit /b %FRONTEND_EXIT%
