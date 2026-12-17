@echo off
chcp 65001 >nul 2>&1
title Publicar Geovisor Alto Paragua en GitHub Pages (Repositorio Independiente)
echo ============================================================================
echo   PUBLICADOR AUTOMATICO - GEOVISOR ALTO PARAGUA (CIPCA / SIV)
echo   (Repositorio independiente: NO modifica geovisor-weimar)
echo ============================================================================

cd /d "%~dp0.."

if exist "C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe" (
    "C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe" scripts\github_actions_sync.py
) else (
    python scripts\github_actions_sync.py
)

git add data\ index.html sw.js manifest.webmanifest img\ scripts\ .github\
git diff --staged --quiet
if %errorlevel%==0 (
    echo [INFO] No hay cambios nuevos para publicar.
) else (
    git commit -m "Actualizacion Geovisor Alto Paragua (Hora Bolivia UTC-4, Viento Vivo, Ley 1720)"
    git push -u origin main
)

echo.
echo [OK] Cambios publicados en https://weimartc-spec.github.io/geovisor-alto-paragua/
pause
