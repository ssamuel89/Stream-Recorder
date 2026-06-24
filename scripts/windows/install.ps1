[CmdletBinding()]
param(
    [string]$ProjectRoot,
    [string]$PythonExe,
    [switch]$SkipPipUpgrade
)

$ErrorActionPreference = "Stop"

if (-not $ProjectRoot) {
    $ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
} else {
    $ProjectRoot = (Resolve-Path $ProjectRoot).Path
}

$venvPath = Join-Path $ProjectRoot ".venv"
$venvPython = Join-Path $venvPath "Scripts\python.exe"
$requirements = Join-Path $ProjectRoot "requirements.txt"

function New-ProjectVenv {
    if ($PythonExe) {
        & $PythonExe -m venv $venvPath
        return
    }

    $pyLauncher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        & $pyLauncher.Source -3 -m venv $venvPath
        return
    }

    $python = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($python) {
        & $python.Source -m venv $venvPath
        return
    }

    throw "Python was not found. Install Python 3 and rerun this script."
}

if (-not (Test-Path $venvPython)) {
    New-ProjectVenv
}

if (-not $SkipPipUpgrade) {
    & $venvPython -m pip install --upgrade pip
}

& $venvPython -m pip install -r $requirements

$streamlink = Join-Path $venvPath "Scripts\streamlink.exe"
if (Test-Path $streamlink) {
    & $streamlink --version
}

Write-Host "Installed Live Stream Recorder dependencies in $venvPath"
Write-Host "Run foreground app: .\scripts\windows\run.ps1"
