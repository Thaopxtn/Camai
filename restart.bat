@echo off
title Khoi dong lai CamAI
echo Dang khoi dong lai cac dich vu cua CamAI...
echo ---------------------------------------
docker compose down
docker compose up -d
echo ---------------------------------------
echo Da khoi dong lai thanh cong!
echo Nhan phim bat ky de thoat...
pause >nul
