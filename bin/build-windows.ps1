$ErrorActionPreference = 'Stop'

$BinDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AssistantDir = Split-Path -Parent $BinDir
$RepoDir = Join-Path $AssistantDir 'capri-desktop'
$OutDir = Join-Path $BinDir 'win-x64'

$dotnet = Get-Command dotnet -ErrorAction SilentlyContinue
if (-not $dotnet) {
    throw '.NET 10 SDK (dotnet) not found on PATH. Install .NET 10 SDK on Windows first.'
}

Write-Output "Publishing Capri (cross/) for win-x64 into $OutDir..."
if (Test-Path -LiteralPath $OutDir) { Remove-Item -LiteralPath $OutDir -Recurse -Force }
New-Item -ItemType Directory -Path $OutDir -Force | Out-Null

& $dotnet.Source publish (Join-Path $RepoDir 'cross\Capri.Cross.csproj') `
    -c Release `
    -r win-x64 `
    --self-contained true `
    -o $OutDir `
    -p:DebugType=none

if ($LASTEXITCODE -ne 0) { throw 'dotnet publish failed.' }

Copy-Item -LiteralPath (Join-Path $RepoDir 'LICENSE.md') -Destination (Join-Path $OutDir 'LICENSE.md') -Force
Copy-Item -LiteralPath (Join-Path $RepoDir 'THIRD-PARTY-NOTICES.md') -Destination (Join-Path $OutDir 'THIRD-PARTY-NOTICES.md') -Force

Write-Output "Done! Launch with: $(Join-Path $BinDir 'run-windows.cmd')"
