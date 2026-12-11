@echo off
rem SERPIN - Telegram collector without stopping: restarts in 30 s if it exits.
rem No session yet (or it was revoked) - the QR for login appears in this window and on the site (Queue page, admin).
rem (Only ASCII here: cmd.exe reads .bat files in the old code page.)
chcp 65001 >nul
cd /d "%~dp0"
:loop
py -3.11 tg.py watch
echo.
echo Telegram collector stopped. Restart in 30 seconds - close the window to cancel.
timeout /t 30 /nobreak >nul
goto loop
