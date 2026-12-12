[CmdletBinding()]
param(
    [int]$Port = 8000,
    [switch]$OpenDashboard
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$jarvisUrl = "http://127.0.0.1:$Port/jarvis"
$logDir = Join-Path $repoRoot ".harness_jarvis"

function Test-JarvisReady {
    try {
        $response = Invoke-WebRequest -Uri $jarvisUrl -UseBasicParsing -TimeoutSec 2
        return $response.StatusCode -eq 200
    }
    catch {
        return $false
    }
}

if (-not (Test-JarvisReady)) {
    $python = Get-Command python.exe -ErrorAction Stop
    & $python.Source -c "import uvicorn" 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw "Python cannot import uvicorn. Run: python -m pip install -r requirements.txt"
    }

    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
    Start-Process -FilePath $python.Source `
        -ArgumentList @("-m", "uvicorn", "server:app", "--host", "127.0.0.1", "--port", "$Port") `
        -WorkingDirectory $repoRoot `
        -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logDir "server.out.log") `
        -RedirectStandardError (Join-Path $logDir "server.err.log") | Out-Null

    $deadline = (Get-Date).AddSeconds(30)
    do {
        Start-Sleep -Seconds 1
        if (Test-JarvisReady) { break }
    } while ((Get-Date) -lt $deadline)

    if (-not (Test-JarvisReady)) {
        throw "Jarvis did not start. Read $logDir\\server.err.log"
    }
}

if ($OpenDashboard) {
    Start-Process $jarvisUrl
}
