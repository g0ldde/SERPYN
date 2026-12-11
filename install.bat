@echo off
rem SERPIN - first run on a new computer: checks Python 3.11, installs the libraries, creates the settings files.
rem (Only ASCII here: cmd.exe reads .bat files in the old code page.)
chcp 65001 >nul
cd /d "%~dp0"
py -3.11 --version >nul 2>nul
if errorlevel 1 (
  echo Python 3.11 is not installed. The download page opens now: take "Windows installer 64-bit", install it, then run this file again.
  if not defined SERPIN_NO_PAUSE start "" https://www.python.org/downloads/release/python-3119/
  if not defined SERPIN_NO_PAUSE pause
  exit /b 1
)
if not exist ".env" copy ".env.example" ".env" >nul
if not exist "tg\.env" copy "tg\.env.example" "tg\.env" >nul
echo Installing libraries, this takes a few minutes...
py -3.11 -m pip install --disable-pip-version-check -r tg\requirements.txt
if errorlevel 1 (
  echo.
  echo Libraries were not installed. Check the internet connection and run this file again.
  if not defined SERPIN_NO_PAUSE pause
  exit /b 1
)
py -3.11 -m pip install --disable-pip-version-check -r whatsapp\requirements.txt
if errorlevel 1 echo WhatsApp library was not installed: everything works except the WhatsApp collector.
echo.
echo Ready. Start the site with site.bat
if not defined SERPIN_NO_PAUSE pause
