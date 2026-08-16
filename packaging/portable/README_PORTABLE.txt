CamAI Portable Package

This package is designed for a Windows machine that already has Docker Desktop
running. It does not require Python, pip, FFmpeg, source build tools, or internet
downloads for Docker images.

Run:
1. Extract the zip.
2. Start Docker Desktop.
3. Double-click RUN_CAMAI.bat.
4. Open http://127.0.0.1:8124 if the browser does not open automatically.

Stop:
- Double-click STOP_CAMAI.bat.

Important:
- A completely empty Windows machine cannot run Linux containers without Docker
  Desktop or another Docker-compatible container runtime.
- NVIDIA GPU acceleration also requires the NVIDIA driver and Docker GPU support
  on the target machine.
- Runtime data is stored in the data folder beside RUN_CAMAI.bat.
