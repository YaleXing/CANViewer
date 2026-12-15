@echo off
cd /d %~dp0
python -m PyInstaller --noconfirm --clean CANViewerTrial.spec
if errorlevel 1 pause
