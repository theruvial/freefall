@echo off
rem Freefall (the Start menu entry): check that a brain answers, or that the
rem bundled brain's files are there, then ask for tasks and run each one
rem with the Windows client in its default mode, dry-run: nothing is clicked
rem or typed. No program of its own: cmd.exe runs this, and the client starts
rem the brain through freefall-brain.cmd (python.exe -I -B) when a task
rem needs one and none answers.
setlocal EnableExtensions DisableDelayedExpansion
title Freefall
set "HERE=%~dp0"
set "CLIENT=%HERE%bin\freefall-windows.exe"

echo Windows preview: Freefall plans each task and shows what it would do.
echo It does not click or type yet.
echo.

rem Is a brain answering? --fake: fake backends, so the check installs no
rem input hooks and captures nothing from the screen; without --text it only
rem connects, and exits 0 when the brain answers and 1 when none does. Any
rem other code (2, 4 and up, or negative when Windows cannot load or stops the
rem client) means the client itself failed: stop and say so, never "ready".
rem An ERRORLEVEL variable in the environment would hide the real code.
set "ERRORLEVEL="
rem An owner token left in the environment from elsewhere would make the
rem client refuse every brain; a brain the client starts gets a fresh one
rem from the client itself.
set "FREEFALL_OWNER_TOKEN="
set "FREEFALL_OWNER_BRAIN="
if not exist "%CLIENT%" goto no_client
"%CLIENT%" --fake >nul 2>&1
set "CODE=%errorlevel%"
if "%CODE%"=="0" goto ready
rem 3: another Freefall's brain answers and serves only the Freefall that
rem started it, and this client cannot start its own either: say so instead.
if "%CODE%"=="3" goto other_freefall
if not "%CODE%"=="1" goto client_failed
rem No brain answers: the client starts the bundled brain itself when a
rem task runs, with a fresh owner token and --only-named-hosted, on the
rem next free port when another program holds 8765, so all this script
rem checks is that the brain's files are there. A brain that already
rem answers needs none of them.
set "MISSING=%HERE%freefall-brain.cmd"
if not exist "%MISSING%" goto missing
set "MISSING=%HERE%brain\python\python.exe"
if not exist "%MISSING%" goto missing
goto ready

:other_freefall
echo Freefall is already running: its brain serves only the Freefall that
echo started it. Close the "Freefall brain" window on the taskbar (and the
echo other Freefall window), then start Freefall again.
goto stop

:no_client
echo Freefall cannot start: the Windows client is missing:
echo   "%CLIENT%"
echo Reinstall Freefall to put it back.
goto stop

:client_failed
echo Freefall cannot start: the Windows client exited with code %CODE%:
echo   "%CLIENT%"
echo Run that file in a terminal to see the error, or reinstall Freefall.
goto stop

:missing
echo Freefall cannot start: the brain the client starts is missing this file:
echo   "%MISSING%"
echo Reinstall Freefall to put it back.
goto stop

:stop
pause
exit /b 1

:ready
echo Freefall is ready. Esc twice stops a task.
echo The client starts the brain when a task runs and stops it afterwards;
echo no brain window stays open between tasks.
echo.

:ask
set "TASK="
set /p "TASK=What should Freefall do? "
if not defined TASK goto ask
rem Delayed expansion keeps & | < > ^ in the task as text; quotes are dropped
rem so the task stays one argument.
setlocal EnableDelayedExpansion
set "TASK=!TASK:"=!"
"!CLIENT!" --text "!TASK!" --seconds 600
endlocal
echo.
goto ask
