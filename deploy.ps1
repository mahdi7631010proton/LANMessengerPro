# LAN Messenger Pro - machine-wide deployment for Windows
#
# Examples:
#   powershell -ExecutionPolicy Bypass -File .\deploy.ps1
#   powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -Autostart
#   powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -NoFirewall
#   powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -Uninstall -RemoveFiles
#   powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -DryRun

[CmdletBinding()]
param(
    [string]$Source = '',
    [string]$Target = (Join-Path $env:ProgramData 'LANMessengerPro'),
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

if ([string]::IsNullOrWhiteSpace($Source)) {
    $Source = $PSScriptRoot
}
if ([string]::IsNullOrWhiteSpace($Source)) {
    $Source = (Get-Location).Path
}

$Source = [System.IO.Path]::GetFullPath($Source)
$Target = [System.IO.Path]::GetFullPath($Target)

$appName = 'LAN Messenger Pro'
$appSlug = 'LANMessengerPro'
$exeName = 'LANMessengerPro.exe'
$processName = 'LANMessengerPro'
$runValueName = 'LANMessengerPro'

$legacyAppName = 'SoftRose'
$legacyExeName = 'SoftRose.exe'
$legacyProcessName = 'SoftRose'
$legacyTarget = Join-Path $env:ProgramData 'SoftRose'

$desktopDir = [Environment]::GetFolderPath('CommonDesktopDirectory')
$commonStartMenu = [Environment]::GetFolderPath('CommonStartMenu')
$startPrograms = Join-Path $commonStartMenu 'Programs'

$desktopLnk = Join-Path $desktopDir 'LAN Messenger Pro.lnk'
$startLnk = Join-Path $startPrograms 'LAN Messenger Pro.lnk'

$legacyDesktopLinks = @(
    (Join-Path $desktopDir 'SoftRose.lnk'),
    (Join-Path $desktopDir 'SoftRose Messenger.lnk')
)

$legacyStartLinks = @(
    (Join-Path $startPrograms 'SoftRose.lnk'),
    (Join-Path $startPrograms 'SoftRose Messenger.lnk')
)

$runKey = 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run'
$exeTarget = Join-Path $Target $exeName


function Test-Admin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)

    return $principal.IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator
    )
}


function Write-Step {
    param([string]$Message)

    Write-Host ('  ' + $Message)
}


function Quote-Argument {
    param([string]$Value)

    if ($null -eq $Value) {
        return '""'
    }

    return '"' + $Value.Replace('"', '\"') + '"'
}


function Get-SourceExecutable {
    $candidates = @(
        (Join-Path $Source 'LANMessengerPro.exe'),
        (Join-Path $Source 'dist\LANMessengerPro.exe')
    )

    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return [System.IO.Path]::GetFullPath($candidate)
        }
    }

    return $null
}


function Get-RunningApplicationProcesses {
    $items = @()

    foreach ($name in @($processName, $legacyProcessName)) {
        $found = Get-Process -Name $name -ErrorAction SilentlyContinue
        if ($found) {
            $items += $found
        }
    }

    return $items
}


function Remove-ApplicationFirewall {
    # Remove both current and legacy rules. Older releases used fixed-port
    # rules, while LAN Messenger Pro uses one program-scoped inbound rule.
    $patterns = @(
        'LAN Messenger Pro*',
        'LANMessengerPro*',
        'SoftRose Messenger*',
        'SoftRose*'
    )

    foreach ($pattern in $patterns) {
        Get-NetFirewallRule `
            -DisplayName $pattern `
            -ErrorAction SilentlyContinue |
            Remove-NetFirewallRule -ErrorAction SilentlyContinue
    }
}


function Add-ApplicationFirewall {
    Remove-ApplicationFirewall

    if (-not (Test-Path -LiteralPath $exeTarget -PathType Leaf)) {
        return
    }

    New-NetFirewallRule `
        -DisplayName 'LAN Messenger Pro (Program)' `
        -Direction Inbound `
        -Action Allow `
        -Program $exeTarget `
        -Profile Any `
        -Description 'LAN Messenger Pro - TLS chat, file transfer and signed LAN discovery' |
        Out-Null
}


function New-ApplicationShortcut {
    param(
        [string]$Path,
        [string]$Exe
    )

    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }

    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($Path)
    $shortcut.TargetPath = $Exe
    $shortcut.WorkingDirectory = $Target
    $shortcut.Description = 'LAN Messenger Pro'
    $shortcut.IconLocation = $Exe + ',0'
    $shortcut.Save()
}


function Remove-Shortcut {
    param([string]$Path)

    if (Test-Path -LiteralPath $Path) {
        Remove-Item -LiteralPath $Path -Force
        Write-Step ('removed ' + $Path)
    }
}


function Remove-AutostartEntries {
    $runPaths = @($runKey)

    Get-ChildItem 'Registry::HKEY_USERS' -ErrorAction SilentlyContinue |
        ForEach-Object {
            $candidate = Join-Path `
                $_.PSPath `
                'Software\Microsoft\Windows\CurrentVersion\Run'

            if (Test-Path -LiteralPath $candidate) {
                $runPaths += $candidate
            }
        }

    foreach ($path in $runPaths) {
        foreach ($name in @($runValueName, $legacyAppName)) {
            Remove-ItemProperty `
                -Path $path `
                -Name $name `
                -ErrorAction SilentlyContinue
        }
    }
}


function Remove-LegacyInstallation {
    if (-not (Test-Path -LiteralPath $legacyTarget)) {
        return
    }

    try {
        $legacyFull = [System.IO.Path]::GetFullPath($legacyTarget)
        $targetFull = [System.IO.Path]::GetFullPath($Target)

        if (
            -not [string]::Equals(
                $legacyFull,
                $targetFull,
                [System.StringComparison]::OrdinalIgnoreCase
            )
        ) {
            Remove-Item `
                -LiteralPath $legacyTarget `
                -Recurse `
                -Force `
                -ErrorAction Stop

            Write-Step ('removed legacy installation ' + $legacyTarget)
        }
    }
    catch {
        Write-Host (
            '  warning: the legacy installation could not be removed: ' +
            $_.Exception.Message
        ) -ForegroundColor Yellow
    }
}


function Invoke-ElevatedCopy {
    if ($NoElevate -or $DryRun) {
        return
    }

    Write-Host ''
    Write-Host (
        'Administrator rights are required. Opening an elevated window...'
    ) -ForegroundColor Yellow

    $arguments = @(
        '-NoProfile',
        '-ExecutionPolicy',
        'Bypass',
        '-File',
        (Quote-Argument $PSCommandPath),
        '-Source',
        (Quote-Argument $Source),
        '-Target',
        (Quote-Argument $Target),
        '-TcpPort',
        [string]$TcpPort,
        '-UdpPort',
        [string]$UdpPort,
        '-NoElevate'
    )

    if ($NoFirewall) {
        $arguments += '-NoFirewall'
    }
    if ($Autostart) {
        $arguments += '-Autostart'
    }
    if ($Uninstall) {
        $arguments += '-Uninstall'
    }
    if ($RemoveFiles) {
        $arguments += '-RemoveFiles'
    }

    try {
        Start-Process `
            -FilePath 'powershell.exe' `
            -Verb RunAs `
            -ArgumentList ($arguments -join ' ') |
            Out-Null
    }
    catch {
        Write-Host (
            'Elevation was cancelled. Right-click PowerShell and choose ' +
            'Run as administrator, then run:'
        ) -ForegroundColor Red

        Write-Host (
            '  powershell -ExecutionPolicy Bypass -File "' +
            $PSCommandPath +
            '"'
        ) -ForegroundColor Red

        exit 1
    }

    exit 0
}


if (-not $DryRun -and -not (Test-Admin)) {
    Invoke-ElevatedCopy
}


Write-Host ''
Write-Host (
    'LAN Messenger Pro - machine-wide deployment'
) -ForegroundColor Cyan
Write-Host ('  target : ' + $Target)
Write-Host ('  source : ' + $Source)

if ($DryRun) {
    Write-Host (
        '  mode   : dry run (nothing will be changed)'
    ) -ForegroundColor Yellow
}

Write-Host ''


if ($Uninstall) {
    if ($DryRun) {
        Write-Step ('would remove ' + $desktopLnk)
        Write-Step ('would remove ' + $startLnk)

        foreach ($link in $legacyDesktopLinks + $legacyStartLinks) {
            Write-Step ('would remove legacy shortcut ' + $link)
        }

        Write-Step 'would remove current and legacy autostart entries'

        if (-not $NoFirewall) {
            Write-Step 'would remove current and legacy firewall rules'
        }

        if ($RemoveFiles) {
            Write-Step ('would remove ' + $Target)
        }

        Write-Host ''
        Write-Host 'Dry-run uninstall finished.' -ForegroundColor Green
        exit 0
    }

    Remove-Shortcut -Path $desktopLnk
    Remove-Shortcut -Path $startLnk

    foreach ($link in $legacyDesktopLinks + $legacyStartLinks) {
        Remove-Shortcut -Path $link
    }

    Remove-AutostartEntries
    Write-Step 'removed current and legacy autostart entries'

    if (-not $NoFirewall) {
        Remove-ApplicationFirewall
        Write-Step 'removed current and legacy firewall rules'
    }

    if ($RemoveFiles) {
        $running = Get-RunningApplicationProcesses

        if ($running) {
            Write-Host (
                'LAN Messenger Pro is still running. Close it from the ' +
                'notification area and run uninstall again.'
            ) -ForegroundColor Red

            exit 1
        }

        if (Test-Path -LiteralPath $Target) {
            Remove-Item `
                -LiteralPath $Target `
                -Recurse `
                -Force

            Write-Step ('removed ' + $Target)
        }
    }

    Write-Host ''
    Write-Host (
        'LAN Messenger Pro was uninstalled. Settings, messages and device ' +
        'identity in %APPDATA%\LANMessengerPro were kept.'
    ) -ForegroundColor Green

    exit 0
}


$sourceExe = Get-SourceExecutable

if (-not $sourceExe) {
    Write-Host (
        'LANMessengerPro.exe was not found in the source folder or its ' +
        'dist subfolder.'
    ) -ForegroundColor Red

    Write-Host ''
    Write-Host 'Build it first on a computer with internet access:'
    Write-Host '  setup.bat'
    Write-Host '  build.bat'

    exit 1
}


$running = Get-RunningApplicationProcesses

if ($running -and -not $DryRun) {
    Write-Host (
        'LAN Messenger Pro or an older SoftRose process is running. ' +
        'Close it from the notification area and run deploy.ps1 again.'
    ) -ForegroundColor Yellow

    exit 1
}


if ($DryRun) {
    Write-Step ('would create ' + $Target)
    Write-Step ('would copy ' + $sourceExe + ' -> ' + $exeTarget)
    Write-Step ('would create shortcut ' + $desktopLnk)
    Write-Step ('would create shortcut ' + $startLnk)
    Write-Step 'would remove old SoftRose shortcuts and autostart entries'

    if (-not $NoFirewall) {
        Write-Step (
            'would allow LANMessengerPro.exe in Windows Firewall ' +
            '(program rule, no fixed port)'
        )
    }

    if ($Autostart) {
        Write-Step ('would add machine-wide autostart: ' + $exeTarget)
    }
    else {
        Write-Step 'would leave machine-wide autostart disabled'
    }

    if (Test-Path -LiteralPath $legacyTarget) {
        Write-Step ('would remove legacy installation ' + $legacyTarget)
    }

    Write-Host ''
    Write-Host 'Dry run finished.' -ForegroundColor Green
    exit 0
}


New-Item `
    -ItemType Directory `
    -Force `
    -Path $Target |
    Out-Null


$sourceFull = [System.IO.Path]::GetFullPath($sourceExe)
$targetFull = [System.IO.Path]::GetFullPath($exeTarget)

if (
    -not [string]::Equals(
        $sourceFull,
        $targetFull,
        [System.StringComparison]::OrdinalIgnoreCase
    )
) {
    Copy-Item `
        -LiteralPath $sourceExe `
        -Destination $exeTarget `
        -Force
}

Write-Step ('installed ' + $exeTarget)


$extraFiles = @(
    'README.md',
    'LANMessengerPro.ico',
    'lanmessenger.ico'
)

foreach ($extra in $extraFiles) {
    $sourceExtra = Join-Path $Source $extra

    if (Test-Path -LiteralPath $sourceExtra -PathType Leaf) {
        Copy-Item `
            -LiteralPath $sourceExtra `
            -Destination (Join-Path $Target $extra) `
            -Force

        Write-Step ('installed ' + $extra)
    }
}


New-ApplicationShortcut `
    -Path $desktopLnk `
    -Exe $exeTarget

Write-Step ('shortcut ' + $desktopLnk)


New-Item `
    -ItemType Directory `
    -Force `
    -Path $startPrograms |
    Out-Null

New-ApplicationShortcut `
    -Path $startLnk `
    -Exe $exeTarget

Write-Step ('shortcut ' + $startLnk)


foreach ($link in $legacyDesktopLinks + $legacyStartLinks) {
    if (Test-Path -LiteralPath $link) {
        Remove-Item -LiteralPath $link -Force
        Write-Step ('removed legacy shortcut ' + $link)
    }
}


Remove-AutostartEntries

if ($Autostart) {
    New-Item -Path $runKey -Force | Out-Null

    Set-ItemProperty `
        -Path $runKey `
        -Name $runValueName `
        -Value ('"' + $exeTarget + '"')

    Write-Step 'machine-wide autostart enabled'
}
else {
    Write-Step 'machine-wide autostart disabled'
}


if (-not $NoFirewall) {
    Add-ApplicationFirewall

    Write-Step (
        'firewall: LANMessengerPro.exe allowed ' +
        '(program rule, no fixed port)'
    )
}


Remove-LegacyInstallation


Write-Host ''
Write-Host 'Deployment finished.' -ForegroundColor Green
Write-Host (
    'Every user gets LAN Messenger Pro shortcuts on the Desktop and ' +
    'in the Start Menu.'
)
Write-Host (
    'Settings, messages and the device identity are stored separately for ' +
    'each user in %APPDATA%\LANMessengerPro.'
)
Write-Host (
    'TCP port ' + $TcpPort +
    ' and discovery port ' + $UdpPort +
    ' are controlled by the application configuration.'
)
