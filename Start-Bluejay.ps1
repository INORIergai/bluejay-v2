$ErrorActionPreference = 'Stop'
Push-Location (Join-Path $PSScriptRoot 'backend')
try {
    $env:PYTHONUTF8 = '1'
    & .\.venv312\Scripts\python.exe .\bluejay_start.py
    if ($LASTEXITCODE -ne 0) { throw "Bluejay exited with code $LASTEXITCODE" }
} finally {
    Pop-Location
}
