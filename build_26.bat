@echo off
cd /d %~dp0
python -m PyInstaller --noconfirm --clean CANViewer26.spec
if errorlevel 1 pause
