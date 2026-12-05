@echo off
setlocal
cd /d "%~dp0"
REM ============================================================
REM  WorkBuddy IMPORT ROLLBACK - TEMPLATE
REM  Usage: ROLLBACK.bat "path\to\pre-import-backup-YYYYMMDD-HHMMSS"
REM  Fully quit WorkBuddy (incl. tray) before starting.
REM ============================================================
set "PY=python"

if "%~1"=="" (
  echo Usage: ROLLBACK.bat "pre-import-backup-dir"
  exit /b 2
)
set "BK=%~1"

echo ==========================================================
echo  Restores workbuddy.db from the newest pre-import backup
echo  and restores the 6 overwritten identity/memory files.
echo  Imported projects\ folders are NOT deleted (new, harmless).
echo ----------------------------------------------------------
echo  Backup dir: %BK%
echo  BEFORE CONTINUING: fully quit WorkBuddy including tray.
echo ==========================================================
echo.
echo  Press any key to ROLL BACK, or close this window to abort.
pause >nul

"%PY%" "%~dp0rollback_import.py" "%BK%" > "%~dp0rollback-run.log" 2>&1
set RC=%ERRORLEVEL%
type "%~dp0rollback-run.log"
echo.
echo  EXIT CODE: %RC%
echo  Full log: %~dp0rollback-run.log
echo.
pause
