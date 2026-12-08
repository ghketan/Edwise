@echo off
setlocal EnableExtensions
title EDWISE Platform Launcher

cd /d "%~dp0"

echo ========================================================
echo   EDWISE - Learning Analytics Platform Launcher
echo ========================================================
echo.

:: Activate virtual environment if present
set "VENV_ACTIVATE="
if exist "venv\Scripts\activate.bat" (
    set "VENV_ACTIVATE=venv\Scripts\activate.bat"
    call "venv\Scripts\activate.bat"
) else if exist ".venv\Scripts\activate.bat" (
    set "VENV_ACTIVATE=.venv\Scripts\activate.bat"
    call ".venv\Scripts\activate.bat"
)

:: Verify Python is available
where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python was not found in PATH. Please install Python 3.12+ and try again.
    pause
    exit /b 1
)

:: Verify Node / npm is available
where npm >nul 2>&1
if errorlevel 1 (
    echo [ERROR] npm was not found in PATH. Please install Node.js 20+ and try again.
    pause
    exit /b 1
)

:: Seed database automatically if edwise.db does not exist yet
if not exist "edwise.db" (
    echo [INFO] Local database not found. Seeding initial demo data...
    python backend\seed_data.py --force
    if errorlevel 1 (
        echo [WARNING] Database seeding failed. Continuing startup anyway...
    )
    echo.
)

:: Install frontend dependencies if missing
if not exist "frontend\node_modules" (
    echo [INFO] Frontend dependencies not found. Running npm install...
    pushd frontend
    call npm install
    popd
    if errorlevel 1 (
        echo [ERROR] Frontend npm install failed.
        pause
        exit /b 1
    )
    echo.
)

echo [1/2] Starting FastAPI Backend on http://127.0.0.1:8000 ...
if defined VENV_ACTIVATE (
    start "EDWISE Backend" /D "%~dp0" cmd /k "call %VENV_ACTIVATE% && python -m uvicorn backend.app.main:app --reload --host 127.0.0.1 --port 8000"
) else (
    start "EDWISE Backend" /D "%~dp0" cmd /k "python -m uvicorn backend.app.main:app --reload --host 127.0.0.1 --port 8000"
)

echo [2/2] Starting Vite Frontend on http://localhost:5173 ...
start "EDWISE Frontend" /D "%~dp0frontend" cmd /k "npm run dev"

echo.
echo Waiting for servers to initialize...
timeout /t 4 /nobreak >nul

echo Opening http://localhost:5173 in your default browser...
start "" "http://localhost:5173"

echo.
echo ========================================================
echo   EDWISE is running!
echo --------------------------------------------------------
echo   Frontend UI : http://localhost:5173
echo   Backend API : http://127.0.0.1:8000
echo   Swagger Docs: http://127.0.0.1:8000/docs
echo --------------------------------------------------------
echo   Demo Accounts (if seeded):
echo     Admin  : admin / Admin@123
echo     Teacher: teacher_sarah / Teacher@123
echo     Student: STU1001 / Student@123
echo ========================================================
echo.
echo Close the "EDWISE Backend" and "EDWISE Frontend" windows to stop the servers.
pause
