@echo off
cd /d "%~dp0\.."
echo Opening Job Battery GUI — Arbetsförmedlingen / Platsbanken...
pythonw "%~dp0job_battery_gui.py" --portal arbetsformedlingen 2>nul
if errorlevel 1 python "%~dp0job_battery_gui.py" --portal arbetsformedlingen
if errorlevel 1 (
  echo Python failed. Try: py "%~dp0job_battery_gui.py" --portal arbetsformedlingen
  pause
)
