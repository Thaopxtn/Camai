@echo off
title Khoi dong CamAI Platform
echo Dang khoi dong cac dich vu cua CamAI Platform...
echo ---------------------------------------
cd platform
docker compose up -d
echo ---------------------------------------
echo He thong da duoc khoi dong (chay ngam)!
echo Truy cap vao he thong tai: http://localhost:8090 hoac http://127.0.0.1:8090
echo Nhan phim bat ky de thoat...
pause >nul
