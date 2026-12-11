@echo off
rem SERPIN - start everything: Telegram collector, WhatsApp collector, local site. Each one has its own window.
cd /d "%~dp0"
start "SERPIN Telegram" cmd /k call "%~dp0tg\run.bat"
start "SERPIN WhatsApp" cmd /k call "%~dp0whatsapp\run.bat"
start "SERPIN site" cmd /k call "%~dp0site.bat"
