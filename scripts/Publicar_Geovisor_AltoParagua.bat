@echo off
chcp 65001 >nul 2>&1
title Publicar Geovisor Alto Paragua en GitHub Pages (Repositorio Independiente)
echo ============================================================================
echo   PUBLICADOR AUTOMATICO - GEOVISOR ALTO PARAGUA (CIPCA / SIV)
echo   (Repositorio independiente: NO modifica geovisor-weimar)
echo ============================================================================

set "GH=D:\Weimar\Documents\ArcGIS\Projects\MyProject17\gh_cli\bin\gh.exe"
cd /d "C:\Users\Weimar\.gemini\antigravity\scratch\geovisor-alto-paragua"

"C:\Program Files\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe" scripts\github_actions_sync.py

git add -A
git commit -m "Actualizacion Geovisor Alto Paragua (Hora Bolivia UTC-4, Viento Vivo, Ley 1720)"
git push -u origin main

echo.
echo [OK] Cambios publicados en https://weimartc-spec.github.io/geovisor-alto-paragua/
pause
