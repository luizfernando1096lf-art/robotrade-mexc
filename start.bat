@echo off
title RoboTrade MEXC
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1

where python >nul 2>nul
if errorlevel 1 (
  echo Python nao encontrado. Instale o Python 3.11+ e tente novamente.
  pause
  exit /b 1
)

python -c "import fastapi, uvicorn, httpx, numpy" >nul 2>nul
if errorlevel 1 (
  echo Instalando dependencias...
  python -m pip install -r requirements.txt
)

echo.
echo  RoboTrade MEXC
echo.

rem Inicia o servidor como processo destacado: fechar esta janela nao derruba o robo.
powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\start-server.ps1"
if errorlevel 1 (
  echo.
  echo Falha ao iniciar. Veja data\server.err.log
  pause
  exit /b 1
)

rem Espera o servidor responder antes de abrir o navegador.
powershell -NoProfile -Command "for ($i=0; $i -lt 30; $i++) { try { Invoke-RestMethod 'http://127.0.0.1:8090/api/health' -TimeoutSec 2 | Out-Null; exit 0 } catch { Start-Sleep -Seconds 1 } }; exit 1"
if errorlevel 1 (
  echo.
  echo O servidor nao respondeu. Veja data\server.err.log
  pause
  exit /b 1
)

echo.
echo  No ar em http://127.0.0.1:8090
echo  Pode fechar esta janela: o robo continua em segundo plano.
echo  Ele tambem inicia sozinho no proximo logon do Windows.
echo.
start "" http://127.0.0.1:8090
ping -n 4 127.0.0.1 >nul
