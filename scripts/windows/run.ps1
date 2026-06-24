[CmdletBinding()]
param(
    [string]$ProjectRoot,
    [string]$HostName = "127.0.0.1",
    [int]$Port = 8765,
    [string]$DataDir = "data"
)

$ErrorActionPreference = "Stop"

if (-not $ProjectRoot) {
    $ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
} else {
    $ProjectRoot = (Resolve-Path $ProjectRoot).Path
}

$venvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    throw "Virtual environment is missing. Run .\scripts\windows\install.ps1 first."
}

Set-Location $ProjectRoot
& $venvPython -m twitch_recorder --host $HostName --port $Port --data-dir $DataDir

