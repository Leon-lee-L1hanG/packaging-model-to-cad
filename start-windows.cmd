@echo off
setlocal
chcp 65001 >nul
py -3.12 -c "import sys" >nul 2>&1
if errorlevel 1 goto usepython
py -3.12 -X utf8 "%~dp0scripts\local_runner.py"
goto finish
:usepython
python -c "import sys;sys.exit(sys.version_info < (3,11))" >nul 2>&1
if not errorlevel 1 goto launch
echo Install 64-bit Python 3.12 for Windows with Tcl/Tk from https://www.python.org/downloads/windows/
pause
exit /b 1
:launch
python -X utf8 "%~dp0scripts\local_runner.py"
:finish
if not errorlevel 1 exit /b 0
pause
exit /b 1
