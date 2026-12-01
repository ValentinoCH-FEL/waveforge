@echo off
REM Copia al USB lo que esta PC ya analizo de tus canciones (tempo, tonalidad, ritmo, huellas,
REM lo que aprendio el juez y tus votos). En la Mac, el instalador lo encuentra en el USB y lo
REM copia: el DJ no tiene que volver a analizar esas canciones. Pesa pocos MB.
REM (Las pistas separadas por la IA no se copian: pesan GB y se rehacen solas.)
setlocal
chcp 65001 >nul
set "DATOS=%USERPROFILE%\.waveforge"
if not exist "%DATOS%\dj_biblioteca.json" (
    echo Esta PC todavia no preparo canciones para el DJ.
    pause & exit /b 1
)
set "USB="
for /f %%d in ('powershell -NoProfile -Command "Get-Volume | Where-Object { $_.DriveType -eq 'Removable' -and $_.DriveLetter } | Select-Object -First 1 -ExpandProperty DriveLetter"') do set "USB=%%d:"
if not defined USB set /p "USB=No encontre el USB. Escribe su letra (ej. E:): "
if not exist "%USB%\" (echo No existe la unidad %USB%. & pause & exit /b 1)
set "DESTINO=%USB%\Waveforge - preparado"
echo Copiando a "%DESTINO%" ...
mkdir "%DESTINO%" 2>nul
copy /y "%DATOS%\dj_biblioteca.json" "%DESTINO%\" >nul
if exist "%DATOS%\dj_transiciones.jsonl" copy /y "%DATOS%\dj_transiciones.jsonl" "%DESTINO%\" >nul
for %%s in (cache_analisis juez dj_perfiles) do if exist "%DATOS%\%%s" robocopy "%DATOS%\%%s" "%DESTINO%\%%s" /E /NFL /NDL /NJH /NJS /NP >nul
echo Listo. En la Mac, corre "Instalar Waveforge (Mac).command" con el USB conectado.
pause
