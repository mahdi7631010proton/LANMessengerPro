# SoftRose Messenger - installer / uninstaller
# Usage:
#   powershell -ExecutionPolicy Bypass -File .\install.ps1
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 -Firewall -Autostart
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 -Uninstall
[CmdletBinding()]
param(
    [switch]$Firewall,
    [switch]$Autostart,
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$bat = Join-Path $root 'SoftRose.bat'
$icon = Join-Path $root 'softrose.ico'
$desktop = [Environment]::GetFolderPath('Desktop')
$programs = [Environment]::GetFolderPath('Programs')
$startup = [Environment]::GetFolderPath('Startup')
$lnkDesktop = Join-Path $desktop 'SoftRose.lnk'
$lnkPrograms = Join-Path $programs 'SoftRose.lnk'
$lnkStartup = Join-Path $startup 'SoftRose.lnk'

function Test-Admin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Find-Python {
    $candidates = New-Object System.Collections.Generic.List[string]
    $py = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($py) {
        try {
            $resolved = & $py.Source -3 -c "import sys;print(sys.executable)" 2>$null
            if ($resolved) { $candidates.Add($resolved.Trim()) }
        } catch { }
    }
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) { $candidates.Add($cmd.Source) }
    foreach ($exe in $candidates) {
        if (-not $exe -or $exe -like '*\WindowsApps\*') { continue }
        if (-not (Test-Path $exe)) { continue }
        try {
            $version = & $exe -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
            if (-not $version) { continue }
            if ([version]$version -lt [version]'3.9') { continue }
            $windowless = Join-Path (Split-Path $exe) 'pythonw.exe'
            if (-not (Test-Path $windowless)) { $windowless = $exe }
            return [pscustomobject]@{ Exe = $exe; Windowless = $windowless; Version = $version.Trim() }
        } catch { }
    }
    return $null
}

function New-SoftRoseShortcut {
    param([string]$Path, [string]$Target, [string]$Arguments, [string]$WorkDir)
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($Path)
    $shortcut.TargetPath = $Target
    $shortcut.Arguments = $Arguments
    $shortcut.WorkingDirectory = $WorkDir
    $shortcut.Description = 'SoftRose LAN Messenger'
    if (Test-Path $icon) { $shortcut.IconLocation = $icon + ',0' }
    $shortcut.Save()
}

function Remove-SoftRoseFirewall {
    # Also removes the old port-scoped TCP/UDP rules from earlier versions.
    Get-NetFirewallRule -DisplayName 'SoftRose Messenger*' -ErrorAction SilentlyContinue |
        Remove-NetFirewallRule -ErrorAction SilentlyContinue
}

function Add-SoftRoseFirewall {
    param([string]$Program)
    Remove-SoftRoseFirewall
    if (-not (Test-Path -LiteralPath $Program -PathType Leaf)) { return }
    New-NetFirewallRule -DisplayName 'SoftRose Messenger (Program)' -Direction Inbound -Action Allow -Program $Program -Profile Any -Description 'SoftRose LAN Messenger - TCP chat, file transfer and UDP discovery' | Out-Null
}

if ($Uninstall) {
    foreach ($lnk in @($lnkDesktop, $lnkPrograms, $lnkStartup)) {
        if (Test-Path $lnk) { Remove-Item -Force $lnk; Write-Host ('removed ' + $lnk) }
    }
    if (Test-Admin) {
        Remove-SoftRoseFirewall
        Write-Host 'firewall rules removed'
    } else {
        Write-Host 'firewall rules were left in place (run as administrator to remove them).'
    }
    Write-Host 'Your messages and settings were kept in %APPDATA%\SoftRose.'
    exit 0
}

$exe = Join-Path $root 'dist\SoftRose.exe'
if ((Test-Path $exe) -and (Test-Path $exe -PathType Leaf)) {
    Write-Host ('Standalone build found: ' + $exe) -ForegroundColor Green
    $target = $exe
    $arguments = ''
} else {
    if (-not (Test-Path $bat)) {
        Write-Error ('Neither SoftRose.bat nor dist\SoftRose.exe was found in ' + $root)
        exit 1
    }
    $python = Find-Python
    if (-not $python) {
        Write-Host ''
        Write-Host 'Python 3.9 or newer was not found.' -ForegroundColor Yellow
        Write-Host 'Install it from https://www.python.org/downloads/windows/ and tick'
        Write-Host '"Add python.exe to PATH" during setup, then run this script again.'
        exit 1
    }
    Write-Host ('Python ' + $python.Version + ' detected.') -ForegroundColor Green
    $target = $python.Windowless
    $arguments = '-m softrose.launcher'
}

New-SoftRoseShortcut -Path $lnkPrograms -Target $target -Arguments $arguments -WorkDir $root
New-SoftRoseShortcut -Path $lnkDesktop -Target $target -Arguments $arguments -WorkDir $root
Write-Host ('Start Menu shortcut: ' + $lnkPrograms)
Write-Host ('Desktop shortcut: ' + $lnkDesktop)

if ($Autostart) {
    New-SoftRoseShortcut -Path $lnkStartup -Target $target -Arguments $arguments -WorkDir $root
    Write-Host 'SoftRose will start when you sign in.'
}

if ($Firewall) {
    if (Test-Admin) {
        if ($target -like '*.exe') {
            Add-SoftRoseFirewall -Program $target
            Write-Host 'Windows Firewall: SoftRose.exe allowed (program rule, no fixed port).' -ForegroundColor Green
        } else {
            Write-Host 'A program firewall rule needs the standalone EXE. Use dist\SoftRose.exe, or allow the firewall prompt when SoftRose starts.' -ForegroundColor Yellow
        }
    } else {
        Write-Host ''
        Write-Host 'Firewall rules need administrator rights.' -ForegroundColor Yellow
        Write-Host 'Open an elevated PowerShell and run:'
        Write-Host ('  powershell -ExecutionPolicy Bypass -File "' + $MyInvocation.MyCommand.Path + '" -Firewall')
        Write-Host 'Or allow SoftRose in the Windows Firewall prompt the first time it runs.'
        Write-Host ''
    }
}

Write-Host ''
Write-Host 'SoftRose is ready. Open it from the Desktop or Start Menu.' -ForegroundColor Green
Write-Host 'For VLAN use, keep the same channel name on every computer.'
