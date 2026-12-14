@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist "sync_app.py" goto missing_files

py -3 -B -c "import sys, tkinter; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 goto launch_py
python -B -c "import sys, tkinter; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 goto launch_python
echo Python 3.9 or later with Tcl/Tk is required. Install it and try again.
set "sync_exit=1"
goto finish

:launch_py
py -3 -B "sync_app.py"
set "sync_exit=%errorlevel%"
goto finish

:launch_python
python -B "sync_app.py"
set "sync_exit=%errorlevel%"
goto finish

:missing_files
echo Extract all tool files to the same folder before launching.
set "sync_exit=1"

:finish
popd
if "%sync_exit%"=="0" exit /b 0
pause
exit /b %sync_exit%
