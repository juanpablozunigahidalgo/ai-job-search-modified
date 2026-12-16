@echo off
cd /d "%~dp0\.."
echo Opening Target Company GUI (LinkedIn company-first)...
pythonw "%~dp0target_company_gui.py" 2>nul
if errorlevel 1 python "%~dp0target_company_gui.py"
if errorlevel 1 (
  echo Python failed. Try: py "%~dp0target_company_gui.py"
  pause
)
