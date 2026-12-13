@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if defined TM_BOARD_PYTHON goto custom
py -3.13 -I -B -c "import sys;sys.exit(sys.version_info[:2] != (3,13))" >nul 2>&1
if not errorlevel 1 goto py313
py -3.12 -I -B -c "import sys;sys.exit(sys.version_info[:2] != (3,12))" >nul 2>&1
if not errorlevel 1 goto py312
python -I -B -c "import sys;sys.exit(sys.version_info[:2] not in ((3,12),(3,13)))" >nul 2>&1
if not errorlevel 1 goto pathpython
echo Python 3.12 or 3.13 is required. Install Python or set TM_BOARD_PYTHON to python.exe.
set "rc=1"
goto finish
:custom
"%TM_BOARD_PYTHON%" -I -B -X utf8 start_board.py
goto result
:py313
py -3.13 -I -B -X utf8 start_board.py
goto result
:py312
py -3.12 -I -B -X utf8 start_board.py
goto result
:pathpython
python -I -B -X utf8 start_board.py
:result
set "rc=%errorlevel%"
:finish
popd
if not defined TM_BOARD_NO_PAUSE pause
exit /b %rc%
