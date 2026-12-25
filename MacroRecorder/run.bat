@echo off
setlocal
cd /d "%~dp0"
if exist .venv\ready2 goto start

where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
%PY% -c "import sys, tkinter; sys.exit(sys.version_info < (3, 9))" || goto nopython
echo Installing (first run only)...
%PY% -m venv .venv || goto failed
.venv\Scripts\python.exe -m pip install -q -r requirements.txt || goto failed
echo ok> .venv\ready2

:start
start "" .venv\Scripts\pythonw.exe macro_recorder.py
exit /b 0

:nopython
echo Python 3.9 or newer is required: https://www.python.org/downloads/
pause
exit /b 1

:failed
echo Installation failed. See the message above.
pause
exit /b 1
