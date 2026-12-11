@echo off
rem SERPIN - WhatsApp collector without stopping: restarts in 30 s if it exits.
rem The session is kept in data\whatsapp.sqlite3, so no new QR is needed. To stop: close this window.
rem (Only ASCII here: cmd.exe reads .bat files in the old code page.)
chcp 65001 >nul
cd /d "%~dp0"
:loop
py -3.11 wa.py watch
echo.
echo WhatsApp collector stopped. Restart in 30 seconds - close the window to cancel.
timeout /t 30 /nobreak >nul
goto loop
