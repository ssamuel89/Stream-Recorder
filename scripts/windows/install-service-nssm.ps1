[CmdletBinding()]
param(
    [string]$ProjectRoot,
    [string]$NssmPath,
    [string]$ServiceName = "TwitchRecorder",
    [string]$DisplayName = "Live Stream Recorder",
    [string]$HostName = "127.0.0.1",
    [int]$Port = 8765,
    [string]$DataDir = "data",
    [switch]$Force,
    [switch]$Start
)

$ErrorActionPreference = "Stop"

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Resolve-Nssm {
    if ($NssmPath) {
        if (-not (Test-Path $NssmPath)) {
            throw "NSSM was not found at $NssmPath"
        }
        return (Resolve-Path $NssmPath).Path
    }

    $command = Get-Command nssm.exe -ErrorAction SilentlyContinue
    if ($command) {
        return $command.Source
    }

    throw "NSSM was not found. Install NSSM or pass -NssmPath C:\Path\To\nssm.exe"
}

if (-not (Test-Administrator)) {
    throw "Run this script from an elevated PowerShell prompt."
}

if (-not $ProjectRoot) {
    $ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
} else {
    $ProjectRoot = (Resolve-Path $ProjectRoot).Path
}

$venvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    & (Join-Path $PSScriptRoot "install.ps1") -ProjectRoot $ProjectRoot
}

$nssm = Resolve-Nssm
$logsDir = Join-Path $ProjectRoot "logs"
New-Item -ItemType Directory -Force -Path $logsDir | Out-Null

$serviceExists = $false
& $nssm status $ServiceName *> $null
if ($LASTEXITCODE -eq 0) {
    $serviceExists = $true
}

if ($serviceExists) {
    if (-not $Force) {
        throw "Service $ServiceName already exists. Rerun with -Force to replace it."
    }
    & $nssm stop $ServiceName *> $null
    & $nssm remove $ServiceName confirm
}

$appParameters = "-m twitch_recorder --host $HostName --port $Port --data-dir `"$DataDir`""

& $nssm install $ServiceName $venvPython
& $nssm set $ServiceName DisplayName $DisplayName
& $nssm set $ServiceName Description "Records selected Twitch and YouTube live streams locally with Streamlink."
& $nssm set $ServiceName AppDirectory $ProjectRoot
& $nssm set $ServiceName AppParameters $appParameters
& $nssm set $ServiceName AppEnvironmentExtra "PYTHONUNBUFFERED=1"
& $nssm set $ServiceName AppStdout (Join-Path $logsDir "twitch-recorder.out.log")
& $nssm set $ServiceName AppStderr (Join-Path $logsDir "twitch-recorder.err.log")
& $nssm set $ServiceName AppRotateFiles 1
& $nssm set $ServiceName AppRotateOnline 1
& $nssm set $ServiceName AppRotateBytes 10485760
& $nssm set $ServiceName AppStopMethodConsole 15000
& $nssm set $ServiceName Start SERVICE_AUTO_START

if ($Start) {
    & $nssm start $ServiceName
}

Write-Host "Installed Windows service $ServiceName."
Write-Host "Dashboard URL: http://$HostName`:$Port"
Write-Host "Manage it with: nssm status|start|stop|restart $ServiceName"
