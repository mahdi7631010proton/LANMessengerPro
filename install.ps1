# LAN Messenger Pro - per-user installer / uninstaller (no admin needed)
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File .\install.ps1
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 -Firewall -Autostart
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 -Uninstall
#
# For a machine-wide install for every user, use deploy.ps1 or
# LANMessengerProSetup.exe instead.

[CmdletBinding()]
param(
    [switch]$Firewall,
    [switch]$Autostart,
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$appName = 'LAN Messenger Pro'
$appSlug = 'LANMessengerPro'

$desktop = [Environment]::GetFolderPath('Desktop')
$programs = [Environment]::GetFolderPath('Programs')
$startup = [Environment]::GetFolderPath('Startup')

$lnkName = 'LAN Messenger Pro.lnk'
$lnkDesktop = Join-Path $desktop $lnkName
$lnkPrograms = Join-Path $programs $lnkName
$lnkStartup = Join-Path $startup $lnkName

$legacyLinks = @()
foreach ($folder in @($desktop, $programs, $startup)) {
    $legacyLinks += (Join-Path $folder 'SoftRose.lnk')
    $legacyLinks += (Join-Path $folder 'SoftRose Messenger.lnk')
}


function Test-Admin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}


function Find-Icon {
    foreach ($name in @('LANMessengerPro.ico', 'lanmessenger.ico', 'softrose.ico')) {
        $candidate = Join-Path $root $name
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }
    return $null
}


function Find-Package {
    foreach ($name in @('lanmessenger', 'softrose')) {
        $launcher = Join-Path (Join-Path $root $name) 'launcher.py'
        if (Test-Path -LiteralPath $launcher -PathType Leaf) {
            return $name
        }
    }
    return $null
}


function Find-Python {
    $venvPy = Join-Path $root '.venv\Scripts\python.exe'
    $candidates = New-Object System.Collections.Generic.List[string]

    if (Test-Path -LiteralPath $venvPy -PathType Leaf) {
        $candidates.Add($venvPy)
    }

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
        if (-not (Test-Path -LiteralPath $exe)) { continue }
        try {
            $version = & $exe -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
            if (-not $version) { continue }
            if ([version]$version.Trim() -lt [version]'3.9') { continue }

            # v2 needs the cryptography package for TLS and device identity.
            & $exe -c "import cryptography" 2>$null
            $hasCrypto = ($LASTEXITCODE -eq 0)

            $windowless = Join-Path (Split-Path $exe) 'pythonw.exe'
            if (-not (Test-Path -LiteralPath $windowless)) { $windowless = $exe }

            return [pscustomobject]@{
                Exe        = $exe
                Windowless = $windowless
                Version    = $version.Trim()
                HasCrypto  = $hasCrypto
            }
        } catch { }
    }
    return $null
}


function New-AppShortcut {
    param([string]$Path, [string]$Target, [string]$Arguments, [string]$WorkDir, [string]$Icon)

    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }

    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($Path)
    $shortcut.TargetPath = $Target
    $shortcut.Arguments = $Arguments
    $shortcut.WorkingDirectory = $WorkDir
    $shortcut.Description = $appName
    if ($Icon) {
        $shortcut.IconLocation = $Icon + ',0'
    } elseif ($Target -like '*.exe') {
        $shortcut.IconLocation = $Target + ',0'
    }
    $shortcut.Save()
}


function Remove-LegacyShortcuts {
    foreach ($lnk in $legacyLinks) {
        if (Test-Path -LiteralPath $lnk) {
            Remove-Item -LiteralPath $lnk -Force
            Write-Host ('removed legacy shortcut ' + $lnk)
        }
    }
}


function Remove-AppFirewall {
    # Removes current rules and the older SoftRose rules (including the
    # port-scoped TCP/UDP rules from early versions).
    foreach ($pattern in @('LAN Messenger Pro*', 'LANMessengerPro*', 'SoftRose Messenger*', 'SoftRose*')) {
        Get-NetFirewallRule -DisplayName $pattern -ErrorAction SilentlyContinue |
            Remove-NetFirewallRule -ErrorAction SilentlyContinue
    }
}


function Add-AppFirewall {
    param([string]$Program)

    Remove-AppFirewall
    if (-not (Test-Path -LiteralPath $Program -PathType Leaf)) { return }

    New-NetFirewallRule `
        -DisplayName 'LAN Messenger Pro (Program)' `
        -Direction Inbound `
        -Action Allow `
        -Program $Program `
        -Profile Any `
        -Description 'LAN Messenger Pro - TLS chat, file transfer and signed LAN discovery' |
        Out-Null
}


# ------------------------------------------------------------------ uninstall

if ($Uninstall) {
    foreach ($lnk in @($lnkDesktop, $lnkPrograms, $lnkStartup)) {
        if (Test-Path -LiteralPath $lnk) {
            Remove-Item -LiteralPath $lnk -Force
            Write-Host ('removed ' + $lnk)
        }
    }
    Remove-LegacyShortcuts

    foreach ($name in @($appSlug, 'SoftRose')) {
        Remove-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' `
            -Name $name -ErrorAction SilentlyContinue
    }

    if (Test-Admin) {
        Remove-AppFirewall
        Write-Host 'firewall rules removed'
    } else {
        Write-Host 'firewall rules were left in place (run as administrator to remove them).'
    }

    Write-Host ''
    Write-Host ('Your messages, settings and device identity were kept in %APPDATA%\' + $appSlug + '.')
    exit 0
}


# -------------------------------------------------------------------- install

$icon = Find-Icon
$exe = $null
foreach ($candidate in @((Join-Path $root 'dist\LANMessengerPro.exe'), (Join-Path $root 'LANMessengerPro.exe'))) {
    if (Test-Path -LiteralPath $candidate -PathType Leaf) {
        $exe = $candidate
        break
    }
}

if ($exe) {
    Write-Host ('Standalone build found: ' + $exe) -ForegroundColor Green
    $target = $exe
    $arguments = ''
} else {
    $package = Find-Package
    if (-not $package) {
        Write-Error ('Neither dist\LANMessengerPro.exe nor the lanmessenger package folder was found in ' + $root)
        exit 1
    }

    $python = Find-Python
    if (-not $python) {
        Write-Host ''
        Write-Host 'Python 3.9 or newer was not found.' -ForegroundColor Yellow
        Write-Host 'Install it from https://www.python.org/downloads/windows/ and tick'
        Write-Host '"Add python.exe to PATH" during setup, then run setup.bat and this script again.'
        exit 1
    }

    if (-not $python.HasCrypto) {
        Write-Host ''
        Write-Host ('Python ' + $python.Version + ' was found, but the cryptography package is missing.') -ForegroundColor Yellow
        Write-Host 'LAN Messenger Pro needs it for TLS and device identity. Run setup.bat first,'
        Write-Host 'then run this script again.'
        exit 1
    }

    Write-Host ('Python ' + $python.Version + ' detected: ' + $python.Exe) -ForegroundColor Green
    $target = $python.Windowless
    $arguments = '-m ' + $package + '.launcher'
}

Remove-LegacyShortcuts

New-AppShortcut -Path $lnkPrograms -Target $target -Arguments $arguments -WorkDir $root -Icon $icon
New-AppShortcut -Path $lnkDesktop -Target $target -Arguments $arguments -WorkDir $root -Icon $icon
Write-Host ('Start Menu shortcut: ' + $lnkPrograms)
Write-Host ('Desktop shortcut: ' + $lnkDesktop)

if ($Autostart) {
    $startArgs = ($arguments + ' --minimized').Trim()
    New-AppShortcut -Path $lnkStartup -Target $target -Arguments $startArgs -WorkDir $root -Icon $icon
    Write-Host 'LAN Messenger Pro will start minimized when you sign in.'
} elseif (Test-Path -LiteralPath $lnkStartup) {
    Remove-Item -LiteralPath $lnkStartup -Force
}

if ($Firewall) {
    if (Test-Admin) {
        if ($target -like '*LANMessengerPro.exe') {
            Add-AppFirewall -Program $target
            Write-Host 'Windows Firewall: LANMessengerPro.exe allowed (program rule, no fixed port).' -ForegroundColor Green
        } else {
            Write-Host 'A program firewall rule needs the standalone EXE. Build dist\LANMessengerPro.exe with build.bat, or allow the firewall prompt when the app starts.' -ForegroundColor Yellow
        }
    } else {
        Write-Host ''
        Write-Host 'Firewall rules need administrator rights.' -ForegroundColor Yellow
        Write-Host 'Open an elevated PowerShell and run:'
        Write-Host ('  powershell -ExecutionPolicy Bypass -File "' + $MyInvocation.MyCommand.Path + '" -Firewall')
        Write-Host 'Or allow LAN Messenger Pro in the Windows Firewall prompt the first time it runs.'
        Write-Host ''
    }
}

Write-Host ''
Write-Host 'LAN Messenger Pro is ready. Open it from the Desktop or Start Menu.' -ForegroundColor Green
Write-Host 'For VLAN use, keep the same channel name on every computer.'
Write-Host 'On first contact with each colleague, compare and approve the device fingerprint in Settings > Security.'
