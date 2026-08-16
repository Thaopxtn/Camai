@echo off
echo ==============================================
echo Building CamAI Launcher using PyInstaller...
echo ==============================================

:: Check if python is installed
python --version >nul 2>&1
IF %ERRORLEVEL% NEQ 0 (
    echo Python is not installed or not in PATH! Please install Python first.
    pause
    exit /b
)

:: Install PyInstaller if not exists
echo Installing PyInstaller...
python -m pip install pyinstaller >nul 2>&1

:: Run PyInstaller
echo Running PyInstaller...
python -m PyInstaller --noconfirm --onedir --windowed --name "CamAI_Launcher" launcher.py

echo.
echo Build completed! Check the 'dist/CamAI_Launcher' folder.
pause
