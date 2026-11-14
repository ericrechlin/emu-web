@echo off
rem Start emu-web on this computer: a local server with the headers the
rem emulators need, using the PowerShell built into Windows. Close the
rem window to stop it.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0serve.ps1"
if errorlevel 1 pause
