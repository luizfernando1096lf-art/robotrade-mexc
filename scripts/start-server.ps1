# Inicia o RoboTrade em segundo plano, sem abrir navegador.
# Se o servidor ja estiver respondendo na porta, nao cria um processo duplicado.
# Uso manual:  powershell -ExecutionPolicy Bypass -File scripts\start-server.ps1

$ErrorActionPreference = 'Stop'
$base = Split-Path -Parent $PSScriptRoot
Set-Location $base

$port = if ($env:PORT) { $env:PORT } else { '8090' }

try {
    Invoke-RestMethod "http://127.0.0.1:$port/api/health" -TimeoutSec 3 | Out-Null
    Write-Host "RoboTrade ja esta no ar na porta $port."
    exit 0
} catch {
    # segue para iniciar
}

$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) {
    $py = @(
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $py) {
    throw "Python nao encontrado. Instale o Python 3.11+ ou ajuste este script."
}

$env:PYTHONUTF8 = '1'
$env:OPEN_BROWSER = '0'
$env:PORT = $port

$logDir = Join-Path $base 'data'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$out = Join-Path $logDir 'server.out.log'
$err = Join-Path $logDir 'server.err.log'

$proc = Start-Process -FilePath $py -ArgumentList 'run.py' `
    -WorkingDirectory $base -WindowStyle Hidden `
    -RedirectStandardOutput $out -RedirectStandardError $err -PassThru

Write-Host "RoboTrade iniciado (PID $($proc.Id)) em http://127.0.0.1:$port"
