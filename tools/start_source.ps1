# One-click source launcher: refresh shortcuts, update main, sync dependencies, start the app.
# Usage: start_source.ps1 [Dev] [AoX] [AoY] [--app-option ...]
#   Defaults: Dev1 ao0 ao1. Arguments starting with "--" are passed to the app unchanged.

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

function Invoke-Step([string]$Script) {
    # Out-Host keeps the step's messages out of this function's return value.
    & $powershell -NoLogo -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot $Script) | Out-Host
    return $LASTEXITCODE -eq 0
}

try {
    Set-Location -LiteralPath $projectRoot
    $positional = @($args | Where-Object { $_ -notlike '--*' })
    $appOptions = @($args | Where-Object { $_ -like '--*' })
    $dev = if ($positional.Count -ge 1) { $positional[0] } else { 'Dev1' }
    $aoX = if ($positional.Count -ge 2) { $positional[1] } else { 'ao0' }
    $aoY = if ($positional.Count -ge 3) { $positional[2] } else { 'ao1' }

    if (-not (Invoke-Step 'create_source_shortcut.ps1')) {
        Write-Host 'A shortcut could not be saved. Continuing startup.' -ForegroundColor Yellow
    }
    Write-Host 'DAQ XY Control (Source) - checking main for updates...'
    if (-not (Invoke-Step 'update_source.ps1')) {
        Write-Host 'Starting the existing local version.' -ForegroundColor Yellow
    }

    $venvPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
        Write-Host 'Creating virtual environment in .venv ...'
        if (Get-Command py -ErrorAction SilentlyContinue) { & py -3 -m venv .venv } else { & python -m venv .venv }
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
            throw 'Could not create .venv. Install Python 3 and try again.'
        }
    }

    # Reinstall only when the dependency files differ from the last successful install.
    $stampFile = Join-Path $projectRoot '.venv\.daq_xy_deps_stamp'
    $sha = [Security.Cryptography.SHA256]::Create()
    $stamp = (@('requirements.txt', 'pyproject.toml') | ForEach-Object {
        [BitConverter]::ToString($sha.ComputeHash([IO.File]::ReadAllBytes((Join-Path $projectRoot $_))))
    }) -join ' '
    $installed = if (Test-Path -LiteralPath $stampFile) { (Get-Content -LiteralPath $stampFile -Raw).Trim() } else { '' }
    if ($installed -ne $stamp) {
        Write-Host 'Installing dependencies...'
        & $venvPython -m pip install --disable-pip-version-check -r requirements.txt
        $ok = $LASTEXITCODE -eq 0
        if ($ok) {
            & $venvPython -m pip install --disable-pip-version-check -e .
            $ok = $LASTEXITCODE -eq 0
        }
        if ($ok) {
            Set-Content -LiteralPath $stampFile -Value $stamp -Encoding ASCII
        } else {
            Write-Host 'Dependency install failed. Trying to start with what is already installed.' -ForegroundColor Yellow
        }
    }

    Write-Host "Starting DAQ XY Control (dev=$dev ao-x=$aoX ao-y=$aoY) ..."
    & $venvPython -m daq_xy_qt_readback --dev $dev --ao-x $aoX --ao-y $aoY @appOptions
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) {
        Write-Host "DAQ XY Control exited with error code $exitCode." -ForegroundColor Red
        Read-Host 'Press Enter to close'
    }
    exit $exitCode
} catch {
    Write-Host "Could not start DAQ XY Control: $($_.Exception.Message)" -ForegroundColor Red
    Read-Host 'Press Enter to close'
    exit 1
}
