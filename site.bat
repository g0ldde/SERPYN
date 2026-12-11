@echo off
rem SERPIN - local site on this computer (no Supabase): http://127.0.0.1:5180. Close the window to stop.
chcp 65001 >nul
cd /d "%~dp0"
py -3.11 -c "import sqlalchemy, pydantic_settings, openpyxl, telethon, qrcode" >nul 2>nul
if errorlevel 1 call "%~dp0install.bat"
cd /d "%~dp0tg"
py -3.11 tg.py site
pause
