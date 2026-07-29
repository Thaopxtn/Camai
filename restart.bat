@echo off
title Khoi dong lai CamAI
pushd "%~dp0"
docker compose down
popd
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start.ps1" -Rebuild
if errorlevel 1 pause
