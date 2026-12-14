param(
  [string]$Runtime = 'D:\apps\bluejay-shell\checked',
  [string]$Compiler = "$env:LOCALAPPDATA\electron-builder\Cache\nsis\nsis-3.0.4.1\Bin\makensis.exe"
)
$ErrorActionPreference = 'Stop'
$manifest = Get-Content "$PSScriptRoot\..\distribution\manifest.json" -Raw | ConvertFrom-Json
$package = Get-Content "$PSScriptRoot\package.json" -Raw | ConvertFrom-Json
if ((Get-Content "$Runtime\version" -Raw).Trim() -ne $package.engines.electron) { throw 'Electron version mismatch' }
$dest = "D:\apps\Bluejay-Packages\desktop-$($package.version)-$(Get-Date -Format yyyyMMddHHmmss)"
New-Item -ItemType Directory -Path $dest | Out-Null
Copy-Item -LiteralPath $Runtime -Destination "$dest\app" -Recurse
Rename-Item -LiteralPath "$dest\app\electron.exe" -NewName Bluejay.exe
$resources = "$dest\app\resources\app"
New-Item -ItemType Directory -Path $resources | Out-Null
foreach ($file in 'main.cjs','preload.cjs','tasks.cjs','workspace.cjs','package.json','..\LICENSE') {
  Copy-Item -LiteralPath "$PSScriptRoot\$file" -Destination $resources
}
Copy-Item -LiteralPath "$PSScriptRoot\..\frontend-enterprise\dist" -Destination $resources -Recurse
Copy-Item -LiteralPath "$PSScriptRoot\setup.nsi" -Destination $dest
& $Compiler /V2 "$dest\setup.nsi"
if ($LASTEXITCODE) { throw 'NSIS build failed' }
$hash = Get-FileHash "$dest\Bluejay-Desktop-x64.exe"
[ordered]@{schema_version=$manifest.schema_version;package_id=$manifest.package_id;name=$package.productName;version=$package.version;kind='nsis';platform='win32-x64';sha256=$hash.Hash} | ConvertTo-Json | Set-Content -Encoding utf8 "$dest\manifest.json"
$dest
