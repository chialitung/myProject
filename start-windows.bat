@echo off
setlocal EnableExtensions
cd /d "%~dp0" || exit /b 1
if not defined TM_BOARD2_ROOT set "TM_BOARD2_ROOT=%~dp0"
if not defined TM_BOARD2_PORT set "TM_BOARD2_PORT=18765"
set "XDG_STATE_HOME=%~dp0.runtime\xdg\state"
set "XDG_CONFIG_HOME=%~dp0.runtime\xdg\config"
set "XDG_CACHE_HOME=%~dp0.runtime\xdg\cache"
set "TMPDIR=%~dp0.runtime\tmp"
if not exist "%XDG_STATE_HOME%" mkdir "%XDG_STATE_HOME%"
if not exist "%XDG_CONFIG_HOME%" mkdir "%XDG_CONFIG_HOME%"
if not exist "%XDG_CACHE_HOME%" mkdir "%XDG_CACHE_HOME%"
if not exist "%TMPDIR%" mkdir "%TMPDIR%"
set "TM_BOARD_DB="
set "DEEPSEEK_API_KEY="
set "TM_BOARD_DEEPSEEK_ENABLED="
set "TM_BOARD2_UPDATE_ENABLED=false"
for /f "tokens=1 delims==" %%V in ('set TM_BOARD_ 2^>nul ^| findstr /v /b "TM_BOARD2_"') do set "%%V="
set "PYEXE="
if defined TM_BOARD2_VENV if exist "%TM_BOARD2_VENV%\Scripts\python.exe" set "PYEXE=%TM_BOARD2_VENV%\Scripts\python.exe"
if not defined PYEXE if exist "%~dp0.venv\Scripts\python.exe" set "PYEXE=%~dp0.venv\Scripts\python.exe"
if defined PYEXE (
  "%PYEXE%" -B "%~dp0start_board2.py" --python "%PYEXE%" %*
) else (
  py -3.12 -B "%~dp0start_board2.py" %*
)
set "RC=%errorlevel%"
endlocal & exit /b %RC%
