@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-SpecAgent.ps1"
if errorlevel 1 pause
