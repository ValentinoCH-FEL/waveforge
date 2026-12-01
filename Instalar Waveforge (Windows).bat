@echo off
REM Instalador de Waveforge para Windows: doble clic.
REM   1. instala Python 3.13 si falta (winget),
REM   2. crea el entorno .venv con todas las dependencias y compila el motor en C++ (iniciar.bat),
REM   3. ofrece instalar ffmpeg,
REM   4. crea accesos directos con icono en el Escritorio y en el menu Inicio.
REM Se puede volver a correr: lo que ya esta hecho no se repite.
setlocal
cd /d "%~dp0"
chcp 65001 >nul
title Instalando Waveforge
echo Instalando Waveforge en: %~dp0
echo.

REM ---- 1. Python ----
echo == 1/4 Python ==
if exist ".venv\Scripts\python.exe" goto :entorno
set "HAY="
where py >nul 2>nul && set "HAY=1"
where python >nul 2>nul && python -c "import sys" >nul 2>nul && set "HAY=1"
for %%v in (313 312 314) do if exist "%LOCALAPPDATA%\Programs\Python\Python%%v\python.exe" set "HAY=1"
if defined HAY goto :entorno
where winget >nul 2>nul || (
    echo No hay Python. Descarga Python 3.13 de https://www.python.org/downloads/
    echo marca "Add python.exe to PATH" y vuelve a abrir este instalador.
    start "" "https://www.python.org/downloads/windows/"
    goto :error
)
echo Instalando Python 3.13 con winget...
winget install --id Python.Python.3.13 -e --scope user --accept-package-agreements --accept-source-agreements || goto :error

:entorno
REM ---- 2. Entorno, dependencias y motor (lo mismo que hace iniciar.bat) ----
echo.
echo == 2/4 Dependencias y motor nativo (la primera vez tarda varios minutos) ==
set "WAVEFORGE_SOLO_INSTALAR=1"
call "%~dp0iniciar.bat" || goto :error
if not exist ".venv\Scripts\pythonw.exe" goto :error
".venv\Scripts\python.exe" -c "import numpy, sounddevice, soundfile, torch, librosa, sklearn, tkinter" || goto :error
echo OK: dependencias

REM ---- 3. ffmpeg ----
echo.
echo == 3/4 ffmpeg (abrir MP3/M4A y descargar) ==
where ffmpeg >nul 2>nul && (echo OK: ffmpeg & goto :accesos)
where winget >nul 2>nul || (echo Aviso: sin ffmpeg ni winget. & goto :accesos)
choice /c SN /m "Falta ffmpeg. Instalarlo ahora con winget"
if errorlevel 2 goto :accesos
winget install --id Gyan.FFmpeg -e --accept-package-agreements --accept-source-agreements

:accesos
REM ---- 4. Accesos directos ----
echo.
echo == 4/4 Accesos directos ==
".venv\Scripts\python.exe" instalador\icono.py ico "%~dp0instalador\Waveforge.ico" >nul
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$w = New-Object -ComObject WScript.Shell;" ^
  "$destinos = @([Environment]::GetFolderPath('Desktop'), (Join-Path ([Environment]::GetFolderPath('Programs')) ''));" ^
  "foreach ($d in $destinos) { $a = $w.CreateShortcut((Join-Path $d 'Waveforge.lnk'));" ^
  "  $a.TargetPath = '%~dp0iniciar.bat'; $a.WorkingDirectory = '%~dp0'; $a.WindowStyle = 7;" ^
  "  $a.IconLocation = '%~dp0instalador\Waveforge.ico'; $a.Description = 'Waveforge'; $a.Save() }" || goto :error
echo OK: Waveforge en el Escritorio y en el menu Inicio
echo.
echo Listo. Waveforge esta instalado.
echo La primera vez que uses la IA se bajan sus modelos (necesita internet unos minutos).
choice /c SN /m "Abrir Waveforge ahora"
if errorlevel 2 exit /b 0
set "WAVEFORGE_SOLO_INSTALAR="
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0app\main.py"
exit /b 0

:error
echo.
echo Algo fallo. Revisa el mensaje de arriba.
pause
exit /b 1
