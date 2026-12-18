@echo off
setlocal EnableExtensions
pushd "%~dp0" >nul 2>nul
if errorlevel 1 (
  echo [MATIN] Cannot access the folder containing this launcher.
  pause
  exit /b 2
)

set "MATIN_DIR=%CD%"
set "PYTHONPATH=%MATIN_DIR%\src;%PYTHONPATH%"
set "MATIN_PYTHON="
set "MATIN_PYTHON_ARGS="

if exist "%MATIN_DIR%\src\matin_commander\launcher.py" (
  where py >nul 2>nul
  if not errorlevel 1 (
    py -3.12 -c "import sys; raise SystemExit(sys.version_info[:2] != (3, 12))" >nul 2>nul
    if not errorlevel 1 (
      set "MATIN_PYTHON=py"
      set "MATIN_PYTHON_ARGS=-3.12"
      goto check_python_dependencies
    )
  )

  where python >nul 2>nul
  if not errorlevel 1 (
    python -c "import sys; raise SystemExit(sys.version_info[:2] != (3, 12))" >nul 2>nul
    if not errorlevel 1 (
      set "MATIN_PYTHON=python"
      goto check_python_dependencies
    )
  )
)
goto find_application

:check_python_dependencies
%MATIN_PYTHON% %MATIN_PYTHON_ARGS% -c "import psutil, fastapi, uvicorn, PySide6, mcp, keyring, websockets, pydantic" >nul 2>nul
if errorlevel 1 (
  echo [MATIN] Python 3.12 was found, but MATIN dependencies are missing.
  echo Install the project dependencies or use the packaged application.
  goto find_application
)

:run_source_launcher
%MATIN_PYTHON% %MATIN_PYTHON_ARGS% -m matin_commander.launcher
set "MATIN_EXIT=%ERRORLEVEL%"
popd
if not "%MATIN_EXIT%"=="0" pause
exit /b %MATIN_EXIT%

:find_application
set "MATIN_APP_EXE="
if exist "%MATIN_DIR%\MATIN Desktop Commander.exe" set "MATIN_APP_EXE=%MATIN_DIR%\MATIN Desktop Commander.exe"

if not defined MATIN_APP_EXE if defined LOCALAPPDATA (
  if exist "%LOCALAPPDATA%\Programs\MATIN Desktop Commander\MATIN Desktop Commander.exe" set "MATIN_APP_EXE=%LOCALAPPDATA%\Programs\MATIN Desktop Commander\MATIN Desktop Commander.exe"
)
if not defined MATIN_APP_EXE if exist "%MATIN_DIR%\dist\MATIN-Desktop-Commander-Portable\MATIN Desktop Commander.exe" set "MATIN_APP_EXE=%MATIN_DIR%\dist\MATIN-Desktop-Commander-Portable\MATIN Desktop Commander.exe"
if not defined MATIN_APP_EXE if exist "%MATIN_DIR%\dist\MATIN Desktop Commander.exe" set "MATIN_APP_EXE=%MATIN_DIR%\dist\MATIN Desktop Commander.exe"

if not defined MATIN_APP_EXE (
  echo [MATIN] No installed or packaged application was found.
  echo Place this BAT beside the application, or install Python 3.12 and project dependencies.
  popd
  pause
  exit /b 2
)

where powershell.exe >nul 2>nul
if errorlevel 1 (
  echo [MATIN] Windows PowerShell is required to safely check for an existing app instance.
  popd
  pause
  exit /b 3
)

for %%I in ("%MATIN_APP_EXE%") do set "MATIN_APP_DIR=%%~dpI"
powershell.exe -NoLogo -NoProfile -NonInteractive -Command "$mutex = [System.Threading.Mutex]::new($false, 'Local\MATINDesktopCommanderLauncher'); $owns = $false; try { $owns = $mutex.WaitOne(0); if (-not $owns) { Write-Output 'MATIN is already starting.'; exit 0 }; try { $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8765/health' -TimeoutSec 1; if ($health.status -eq 'ok' -and $health.loopback) { Write-Output 'MATIN Desktop Commander is already running.'; exit 0 } } catch {}; if (Get-Process -Name 'MATIN Desktop Commander' -ErrorAction SilentlyContinue) { Write-Output 'MATIN is running; no second instance was started.'; exit 0 }; Start-Process -FilePath $env:MATIN_APP_EXE -WorkingDirectory $env:MATIN_APP_DIR; Write-Output 'MATIN DESKTOP started.' } catch { Write-Error ('MATIN launch failed (' + $_.Exception.GetType().Name + ').'); exit 1 } finally { if ($owns) { $mutex.ReleaseMutex() }; $mutex.Dispose() }"
set "MATIN_EXIT=%ERRORLEVEL%"
popd
if not "%MATIN_EXIT%"=="0" pause
exit /b %MATIN_EXIT%
