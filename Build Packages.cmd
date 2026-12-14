@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist "build_packages.py" goto missing_files

py -3 -B -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 goto build_py
python -B -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 goto build_python
echo Python 3.9 or later is required to check program files.
set "build_exit=1"
goto finish

:build_py
py -3 -B "build_packages.py"
set "build_exit=%errorlevel%"
goto finish

:build_python
python -B "build_packages.py"
set "build_exit=%errorlevel%"
goto finish

:missing_files
echo Keep all project files in the same folder before building.
set "build_exit=1"

:finish
popd
pause
exit /b %build_exit%
