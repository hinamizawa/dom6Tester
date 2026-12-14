@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if defined DOM6_DESKTOP_PYTHON goto configured

python.exe -B -c "import sys; sys.exit(not sys.version_info >= (3, 10))" >nul 2>&1
if not errorlevel 1 goto python
py.exe -3 -B -c "import sys; sys.exit(not sys.version_info >= (3, 10))" >nul 2>&1
if not errorlevel 1 goto py
goto missing

:configured
"%DOM6_DESKTOP_PYTHON%" -B -c "import sys; sys.exit(not sys.version_info >= (3, 10))" >nul 2>&1
if errorlevel 1 goto missing
"%DOM6_DESKTOP_PYTHON%" -B -X utf8 -m dom6arena web %*
goto finish

:python
python.exe -B -X utf8 -m dom6arena web %*
goto finish

:py
py.exe -3 -B -X utf8 -m dom6arena web %*
goto finish

:missing
echo Dom6Tester requires Python 3.10 or newer. Check Python or DOM6_DESKTOP_PYTHON.
if "%~1"=="" pause
popd
exit /b 1

:finish
set "launcherStatus=%errorlevel%"
if not "%launcherStatus%"=="0" if "%~1"=="" pause
popd
exit /b %launcherStatus%
