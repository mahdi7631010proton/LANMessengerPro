# SoftRose Messenger - machine-wide deployment (all users)
#
#   powershell -ExecutionPolicy Bypass -File .\deploy.ps1
#   powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -Autostart
#   powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -NoFirewall
#   powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -Uninstall
#   powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -DryRun
[CmdletBinding()]
param(
    [string]$Source = '',
    [string]$Target = (Join-Path $env:ProgramData 'SoftRose'),
    [int]$TcpPort = 45900,
    [int]$UdpPort = 45911,
    [switch]$NoFirewall,
    [switch]$Autostart,
    [switch]$Uninstall,
    [switch]$RemoveFiles,
    [switch]$NoElevate,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($Source)) { $Source = $PSScriptRoot }
if ([string]::IsNullOrWhiteSpace($Source)) { $Source = (Get-Location).Path }
$appName = 'SoftRose'
$desktopDir = [Environment]::GetFolderPath('CommonDesktopDirectory')
$startPrograms = Join-Path ([Environment]::GetFolderPath('CommonStartMenu')) 'Programs'
$desktopLnk = Join-Path $desktopDir 'SoftRose.lnk'
$startLnk = Join-Path $startPrograms 'SoftRose.lnk'
$runKey = 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run'
$exeTarget = Join-Path $Target 'SoftRose.exe'

function Test-Admin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Write-Step {
    param([string]$Message)
    Write-Host ('  ' + $Message)
}

function Remove-SoftRoseFirewall {
    # Remove legacy port-scoped rules as well as the current program-scoped rule.
    Get-NetFirewallRule -DisplayName 'SoftRose Messenger*' -ErrorAction SilentlyContinue |
        Remove-NetFirewallRule -ErrorAction SilentlyContinue
}

function Add-SoftRoseFirewall {
    # Allow only the installed executable. No fixed inbound port stays open, so an
    # idle or closed SoftRose leaves no port-scoped firewall opening behind.
    Remove-SoftRoseFirewall
    if (-not (Test-Path -LiteralPath $exeTarget)) { return }
    New-NetFirewallRule -DisplayName 'SoftRose Messenger (Program)' -Direction Inbound -Action Allow -Program $exeTarget -Profile Any -Description 'SoftRose LAN Messenger - TCP chat, file transfer and UDP discovery' | Out-Null
}

function New-SoftRoseShortcut {
    param([string]$Path, [string]$Exe)
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($Path)
    $shortcut.TargetPath = $Exe
    $shortcut.WorkingDirectory = $Target
    $shortcut.Description = 'SoftRose LAN Messenger'
    $shortcut.IconLocation = $Exe + ',0'
    $shortcut.Save()
}

function Invoke-ElevatedCopy {
    if ($NoElevate -or $DryRun) { return }
    Write-Host ''
    Write-Host 'Administrator rights are required. Opening an elevated window...' -ForegroundColor Yellow
    $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $PSCommandPath + '"'))
    $arguments += @('-Target', ('"' + $Target + '"'), '-TcpPort', $TcpPort, '-UdpPort', $UdpPort)
    if ($NoFirewall) { $arguments += '-NoFirewall' }
    if ($Autostart) { $arguments += '-Autostart' }
    if ($Uninstall) { $arguments += '-Uninstall' }
    if ($RemoveFiles) { $arguments += '-RemoveFiles' }
    try {
        Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList ($arguments -join ' ') | Out-Null
    } catch {
        Write-Host 'Elevation was cancelled. Right-click PowerShell, choose Run as administrator,' -ForegroundColor Red
        Write-Host ('then run: powershell -ExecutionPolicy Bypass -File "' + $PSCommandPath + '"') -ForegroundColor Red
        exit 1
    }
    exit
}

if (-not $DryRun -and -not (Test-Admin)) { Invoke-ElevatedCopy }

Write-Host ''
Write-Host 'SoftRose Messenger - machine-wide deployment' -ForegroundColor Cyan
Write-Host ('  target : ' + $Target)
Write-Host ('  source : ' + $Source)
if ($DryRun) { Write-Host '  mode   : dry run (nothing will be changed)' -ForegroundColor Yellow }
Write-Host ''

if ($Uninstall) {
    if (-not $DryRun) {
        foreach ($lnk in @($desktopLnk, $startLnk)) {
            if (Test-Path $lnk) { Remove-Item -Force $lnk; Write-Step ('removed ' + $lnk) }
        }
        $runPaths = @($runKey)
        Get-ChildItem 'Registry::HKEY_USERS' -ErrorAction SilentlyContinue | ForEach-Object {
            $candidate = Join-Path $_.PSPath 'Software\Microsoft\Windows\CurrentVersion\Run'
            if (Test-Path $candidate) { $runPaths += $candidate }
        }
        foreach ($path in $runPaths) {
            Remove-ItemProperty -Path $path -Name $appName -ErrorAction SilentlyContinue
        }
        Write-Step 'removed autostart entry'
        if (-not $NoFirewall) { Remove-SoftRoseFirewall; Write-Step 'removed firewall rules' }
        $removedFiles = $true
        if ($RemoveFiles) {
            $running = Get-Process -Name $appName -ErrorAction SilentlyContinue
            if ($running) {
                Write-Host 'SoftRose is still running. Close it from the notification area and run the uninstall again.' -ForegroundColor Red
                $removedFiles = $false
            } else {
                if (Test-Path $Target) { Remove-Item -Recurse -Force $Target; Write-Step ('removed ' + $Target) }
            }
        }
        if (-not $removedFiles) {
            Write-Host ''
            Write-Host 'Uninstall did not finish because SoftRose is running.' -ForegroundColor Red
            exit 1
        }
        Write-Host ''
        Write-Host 'Uninstalled. Settings and messages in %APPDATA%\SoftRose were kept.' -ForegroundColor Green
    } else {
        Write-Step ('would remove ' + $desktopLnk)
        Write-Step ('would remove ' + $startLnk)
        Write-Step 'would remove the autostart entry'
        if (-not $NoFirewall) { Write-Step 'would remove the firewall rules' }
        if ($RemoveFiles) { Write-Step ('would remove ' + $Target) }
    }
    exit 0
}

$sourceExe = Join-Path $Source 'dist\SoftRose.exe'
if (-not (Test-Path $sourceExe)) { $sourceExe = Join-Path $Source 'SoftRose.exe' }
if (-not (Test-Path $sourceExe)) {
    Write-Host 'dist\SoftRose.exe was not found.' -ForegroundColor Red
    Write-Host 'Build it first on a machine with internet access:'
    Write-Host '  setup.bat'
    Write-Host '  build.bat'
    exit 1
}

$running = Get-Process -Name $appName -ErrorAction SilentlyContinue
if ($running -and -not $DryRun) {
    Write-Host 'SoftRose is running. Close the window and run deploy.ps1 again.' -ForegroundColor Yellow
    exit 1
}

if ($DryRun) {
    Write-Step ('would create ' + $Target)
    Write-Step ('would copy ' + $sourceExe + ' -> ' + $exeTarget)
    Write-Step ('would create shortcut ' + $desktopLnk)
    Write-Step ('would create shortcut ' + $startLnk)
    if (-not $NoFirewall) { Write-Step 'would allow SoftRose.exe in Windows Firewall (program rule, no fixed port)' }
    if ($Autostart) { Write-Step ('would add autostart entry: ' + $exeTarget) }
    Write-Host ''
    Write-Host 'Dry run finished.' -ForegroundColor Green
    exit 0
}

New-Item -ItemType Directory -Force -Path $Target | Out-Null
if ([System.IO.Path]::GetFullPath($sourceExe) -ne [System.IO.Path]::GetFullPath($exeTarget)) {
    Copy-Item -Force $sourceExe $exeTarget
}
Write-Step ('installed ' + $exeTarget)

foreach ($extra in @('README.md', 'softrose.ico')) {
    $sourceExtra = Join-Path $Source $extra
    if (Test-Path $sourceExtra) { Copy-Item -Force $sourceExtra (Join-Path $Target $extra) }
}

New-SoftRoseShortcut -Path $desktopLnk -Exe $exeTarget
Write-Step ('shortcut ' + $desktopLnk)
New-Item -ItemType Directory -Force -Path $startPrograms | Out-Null
New-SoftRoseShortcut -Path $startLnk -Exe $exeTarget
Write-Step ('shortcut ' + $startLnk)

if ($Autostart) {
    New-Item -Path $runKey -Force | Out-Null
    Set-ItemProperty -Path $runKey -Name $appName -Value ('"' + $exeTarget + '"')
    Write-Step 'autostart enabled for every user'
}

if (-not $NoFirewall) {
    Add-SoftRoseFirewall
    Write-Step 'firewall: SoftRose.exe allowed (program rule, no fixed port)'
}

Write-Host ''
Write-Host 'Deployment finished.' -ForegroundColor Green
Write-Host 'Every user gets the Desktop and Start Menu shortcuts.'
Write-Host 'Settings and messages are stored per user in %APPDATA%\SoftRose.'
