@echo off
setlocal
cd /d "%~dp0"
REM ============================================================
REM  WorkBuddy DATA IMPORT - TEMPLATE
REM  Edit the 4 variables below before running. All paths must be
REM  absolute. Fully quit WorkBuddy (incl. tray) before starting.
REM ============================================================
set "PY=python"
set "SNAP=SET_ME_SNAPSHOT_ZIP"
set "WM=SET_ME_WORKSPACE_MEMORY_ZIP"
set "SRCUID=SET_ME_SOURCE_UID"
set "SCRIPT=%~dp0import_workbuddy.py"
set "PYTHONIOENCODING=gbk"

if "%SNAP:~0,7%"=="SET_ME_" (
  echo ERROR: edit SNAP / WM / SRCUID in this .bat first.
  exit /b 2
)

echo ==========================================================
echo  Target root : %%USERPROFILE%%\.workbuddy  (override with WORKBUDDY_CONFIG_DIR)
echo  Snapshot    : %SNAP%
echo  Memory pack : %WM%
echo  Source UID  : %SRCUID%
echo ----------------------------------------------------------
echo  BEFORE CONTINUING: fully quit WorkBuddy, INCLUDING the
echo  tray icon and background processes.
echo ==========================================================
echo.
echo  Press any key to START, or close this window to abort.
pause >nul

echo.
echo  Running import ...
"%PY%" "%SCRIPT%" --snapshot "%SNAP%" --workspace-memory "%WM%" --source-uid %SRCUID% --apply > "%~dp0import-run.log" 2>&1
set RC=%ERRORLEVEL%
type "%~dp0import-run.log"
echo.
echo  EXIT CODE: %RC%
if "%RC%"=="0" (
  echo  RESULT: PASS - restart WorkBuddy, then verify visible sessions.
) else (
  echo  RESULT: FAILED - do NOT restart yet. Run ROLLBACK.bat.
)
echo.
echo  Full log : %~dp0import-run.log
echo.
pause
