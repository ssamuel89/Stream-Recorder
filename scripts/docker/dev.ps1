[CmdletBinding()]
param(
    [string]$ProjectRoot,
    [int]$Port = 8765,
    [switch]$Detached
)

$ErrorActionPreference = "Stop"

if (-not $ProjectRoot) {
    $ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
} else {
    $ProjectRoot = (Resolve-Path $ProjectRoot).Path
}

$env:TWITCH_RECORDER_HOST_PORT = "$Port"
Set-Location $ProjectRoot

if ($Detached) {
    docker compose up --build -d
} else {
    docker compose up --build
}
