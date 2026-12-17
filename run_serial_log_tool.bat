@echo off
chcp 65001 >nul
python "%~dp0serial_log_tool.py"
if errorlevel 1 pause
