@echo off
REM Vuelve a armar la noche de demostracion con la fecha y la hora de HOY.
REM Usarlo el dia de la demo, antes de mostrarla. BORRA todo lo cargado en bar.db.
cd /d "%~dp0"
echo.
echo  Esto BORRA todo lo cargado y arma la noche de demo con la hora de ahora.
set /p RESPUESTA= Escribi SI para seguir: 
if /I not "%RESPUESTA%"=="SI" (
  echo  Cancelado. No se toco nada.
  pause
  exit /b
)
python crear_base.py
echo  Listo. Ahora abri iniciar.bat
pause
