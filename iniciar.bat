@echo off
REM Doble clic para prender Bar Referencia
cd /d "%~dp0"
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
  echo.
  echo   Hace falta Python 3.10 o mas nuevo. Instalalo desde python.org
  echo   ^(tilda "Add python.exe to PATH"^) y volve a abrir este archivo.
  pause
  exit /b
)
python -m pip install --quiet flask qrcode
if not exist bar.db python crear_base.py
start "" http://localhost:5000
python app.py
pause
