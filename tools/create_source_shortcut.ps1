[CmdletBinding()]
param(
    [string]$DestinationDirectory
)

# Create "DAQ XY Control (Source)" shortcuts on the Desktop and in the Start menu.
# The shortcut carries the same AppUserModelID the app sets at startup
# (APP_USER_MODEL_ID in src\daq_xy_qt_readback\daq_xy_qt_readback.py), so the
# running window groups under it on the taskbar and can be pinned there.

$ErrorActionPreference = 'Stop'
$appId = 'daq_xy_qt_readback.DAQXYControl'
$shortcutName = 'DAQ XY Control (Source).lnk'
try {
    $projectRoot = Split-Path -Parent $PSScriptRoot
    $launcher = Join-Path $PSScriptRoot 'start_source.ps1'
    $icon = Join-Path $projectRoot 'src\daq_xy_qt_readback\assets\daq_xy_control_unique.ico'
    foreach ($required in @($launcher, $icon)) {
        if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
            throw "Project file is missing: $required. Clone the complete project first."
        }
    }
    $destinations = if ($DestinationDirectory) {
        @($DestinationDirectory)
    } else {
        @([Environment]::GetFolderPath('DesktopDirectory'), [Environment]::GetFolderPath('Programs'))
    }
    Add-Type -Path (Join-Path $PSScriptRoot 'windows_shortcut.cs')
    $target = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $arguments = '-NoLogo -NoProfile -ExecutionPolicy Bypass -File "' + $launcher + '"'
    $description = 'Update main, then start DAQ XY Control from this source folder.'
    $failed = $false
    foreach ($directory in $destinations) {
        try {
            if (-not $directory -or -not (Test-Path -LiteralPath $directory -PathType Container)) {
                throw "Shortcut destination does not exist: $directory"
            }
            $shortcutPath = Join-Path $directory $shortcutName
            [DaqXy.SourceShortcut]::Save($shortcutPath, $target, $arguments, $projectRoot, $icon, $appId, $description)
            if (-not (Test-Path -LiteralPath $shortcutPath -PathType Leaf)) {
                throw "Windows did not save the shortcut: $shortcutPath"
            }
            Write-Host "Shortcut ready: $shortcutPath"
        } catch {
            Write-Warning "Could not save shortcut: $($_.Exception.Message)"
            $failed = $true
        }
    }
    if ($failed) { exit 1 }
    exit 0
} catch {
    Write-Host "Could not create shortcut: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
