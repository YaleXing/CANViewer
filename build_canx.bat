@echo off
cd /d %~dp0
if exist build_native.bat call build_native.bat
python -m PyInstaller --noconfirm --clean CANx.spec
if errorlevel 1 pause
