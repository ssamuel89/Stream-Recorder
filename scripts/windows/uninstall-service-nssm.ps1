[CmdletBinding()]
param(
    [string]$NssmPath,
    [string]$ServiceName = "TwitchRecorder"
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

$nssm = Resolve-Nssm
& $nssm stop $ServiceName *> $null
& $nssm remove $ServiceName confirm
Write-Host "Removed Windows service $ServiceName."

