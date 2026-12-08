@echo off
rem ---------------------------------------------------------------------------
rem  Iris launcher (put on PATH by the installer).
rem  It is a batch file on purpose: batch files run inside the calling cmd
rem  window, so "iris --launch" can change folder and activate the environment.
rem  Variables are cleared at the end so nothing leaks into your session.
rem ---------------------------------------------------------------------------
for %%I in ("%~dp0..") do set "__IRIS_ROOT=%%~fI"
set "__IRIS_PY="
if exist "%__IRIS_ROOT%\.python" set /p __IRIS_PY=<"%__IRIS_ROOT%\.python"
if not defined __IRIS_PY set "__IRIS_PY=python"
set "__IRIS_RC=0"

if /i "%~1"=="--launch"    goto :launch
if /i "%~1"=="-init"       goto :init
if /i "%~1"=="--init"      goto :init
if /i "%~1"=="--update"    goto :update
if /i "%~1"=="--uninstall" goto :uninstall
if /i "%~1"=="-om"         goto :manager
if /i "%~1"=="--opt-mods"  goto :manager
if exist "%__IRIS_ROOT%\.venv\Scripts\iris.exe" goto :app
echo Iris is installed but not set up yet. Run:  iris -init
set "__IRIS_RC=1"
goto :done

:app
"%__IRIS_ROOT%\.venv\Scripts\iris.exe" %*
set "__IRIS_RC=%ERRORLEVEL%"
goto :done

:manager
"%__IRIS_PY%" "%__IRIS_ROOT%\iris_manager.py" %*
set "__IRIS_RC=%ERRORLEVEL%"
goto :done

:update
rem The update replaces this file while it runs: keep the call and the exit on one line.
"%__IRIS_PY%" "%__IRIS_ROOT%\iris_manager.py" %* & set "__IRIS_ROOT=" & set "__IRIS_PY=" & set "__IRIS_RC=" & exit /b

:uninstall
rem Leave the Iris folder and environment first, Windows can't delete a folder in use.
if /i "%VIRTUAL_ENV%"=="%__IRIS_ROOT%\.venv" call "%__IRIS_ROOT%\.venv\Scripts\deactivate.bat"
for %%I in (.) do set "__IRIS_CWD=%%~fI"
call set "__IRIS_REST=%%__IRIS_CWD:%__IRIS_ROOT%=%%"
if /i not "%__IRIS_REST%"=="%__IRIS_CWD%" cd /d "%USERPROFILE%"
set "__IRIS_CWD=" & set "__IRIS_REST="
"%__IRIS_PY%" "%__IRIS_ROOT%\iris_manager.py" %* & set "__IRIS_ROOT=" & set "__IRIS_PY=" & set "__IRIS_RC=" & exit /b

:init
"%__IRIS_PY%" "%__IRIS_ROOT%\iris_manager.py" %*
if errorlevel 1 (set "__IRIS_RC=1" & goto :done)
goto :activate

:launch
"%__IRIS_PY%" "%__IRIS_ROOT%\iris_manager.py" --ensure-venv
if errorlevel 1 (set "__IRIS_RC=1" & goto :done)
goto :activate

:activate
rem Started from PowerShell (or any other program) we run in a child cmd: open a cmd shell instead.
echo(%CMDCMDLINE%| findstr /i /c:" /c " >nul
if errorlevel 1 goto :activate_here
echo Opening a cmd shell with the Iris environment. Type exit to go back.
rem (the variables are expanded before they are cleared, so the new shell starts clean)
set "__IRIS_ROOT=" & set "__IRIS_PY=" & set "__IRIS_RC=" & cmd /k "cd /d "%__IRIS_ROOT%" && "%__IRIS_ROOT%\.venv\Scripts\activate.bat""
goto :done

:activate_here
cd /d "%__IRIS_ROOT%"
call "%__IRIS_ROOT%\.venv\Scripts\activate.bat"
goto :done

:done
set "__IRIS_ROOT=" & set "__IRIS_PY=" & set "__IRIS_RC=" & exit /b %__IRIS_RC%
