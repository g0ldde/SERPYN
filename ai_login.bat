@echo off
rem SERPIN - sign in to Claude for the "send to analysis" button. The sign-in is confirmed in the browser.
chcp 65001 >nul
cd /d "%~dp0tg"
py -3.11 tg.py ai-login
pause
