@echo off
cd /d "%~dp0"
py motor_test_gui.py
if errorlevel 1 pause
