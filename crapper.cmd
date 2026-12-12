@echo off
rem Run crapper on Windows, creating or rebuilding its local .venv as needed.
setlocal
set "ERRORLEVEL="
set "TOOL=crapper"
set "ROOT=%~dp0"
set "HELPER=%ROOT%_win_venv.py"
set "PY=%ROOT%.venv\Scripts\python.exe"

if not exist "%HELPER%" goto missing_helper
if not exist "%PY%" goto find_python
"%PY%" -I -X utf8 "%HELPER%" probe "%TOOL%" "%ROOT%." >nul 2>nul
if %ERRORLEVEL% equ 0 goto run

:find_python
call py -3 -I -X utf8 "%%HELPER%%" check-boot >nul 2>nul
if %ERRORLEVEL% equ 0 goto boot_py
call python -I -X utf8 "%%HELPER%%" check-boot >nul 2>nul
if %ERRORLEVEL% equ 0 goto boot_python
>&2 echo No usable Python 3.11+ found; tried py -3 and python.
exit /b 1

:boot_py
call py -3 -I -X utf8 "%%HELPER%%" ensure "%TOOL%" "%%ROOT%%." py 1>&2
if %ERRORLEVEL% neq 0 exit /b %ERRORLEVEL%
goto run

:boot_python
call python -I -X utf8 "%%HELPER%%" ensure "%TOOL%" "%%ROOT%%." python 1>&2
if %ERRORLEVEL% neq 0 exit /b %ERRORLEVEL%
goto run

:run
"%PY%" -I -X utf8 -m %TOOL% %*
exit /b %ERRORLEVEL%

:missing_helper
>&2 echo Missing launcher helper: "%HELPER%"
exit /b 1
