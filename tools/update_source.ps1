# Fast-forward a clean main branch from its configured upstream. Never merges,
# rebases, resets or switches branches; on any doubt it stops and changes nothing.
param([string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot))
$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath($ProjectRoot).TrimEnd('\', '/')
Set-Location -LiteralPath $root

function Stop-Update([string]$Message) {
    Write-Host "Update skipped: $Message" -ForegroundColor Yellow
    exit 1
}
function Git-Text([string[]]$GitArgs) {
    # Windows PowerShell turns redirected native stderr into errors under 'Stop'.
    $ErrorActionPreference = 'Continue'
    $result = & git @GitArgs 2>$null
    if ($LASTEXITCODE -ne 0) { return $null }
    return ($result -join "`n").Trim()
}
function Assert-Safe {
    # Untracked files are left alone; a fast-forward refuses to overwrite them.
    $status = Git-Text @('status', '--porcelain=v1', '--untracked-files=no')
    if ($null -eq $status) { Stop-Update 'Could not inspect the working tree.' }
    if ($status -ne '') { Stop-Update 'Tracked files have local changes. Commit or revert them before updating.' }
    $gitDir = Git-Text @('rev-parse', '--absolute-git-dir')
    if (-not $gitDir) { Stop-Update 'Could not locate the Git directory.' }
    foreach ($name in @('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'BISECT_LOG', 'rebase-merge', 'rebase-apply', 'sequencer', 'index.lock')) {
        if (Test-Path -LiteralPath (Join-Path $gitDir $name)) { Stop-Update "A Git operation may be in progress ($name)." }
    }
}

try {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Stop-Update 'Git was not found on PATH.' }
    $top = Git-Text @('rev-parse', '--show-toplevel')
    if (-not $top -or ([IO.Path]::GetFullPath($top).TrimEnd('\', '/') -ine $root)) {
        Stop-Update 'This folder is not the root of a Git clone.'
    }
    $branch = Git-Text @('symbolic-ref', '--quiet', '--short', 'HEAD')
    if ($branch -ne 'main') { Stop-Update "The current branch is '$branch', not main; no branch was changed." }
    $remote = Git-Text @('config', '--get', 'branch.main.remote')
    $merge = Git-Text @('config', '--get', 'branch.main.merge')
    if (-not $remote -or $remote -eq '.' -or $merge -ne 'refs/heads/main') {
        Stop-Update 'main does not track a remote main branch.'
    }
    if ($remote -notmatch '^[A-Za-z0-9._/-]+$') { Stop-Update 'The configured remote name cannot be used safely.' }
    Assert-Safe
    $originalHead = Git-Text @('rev-parse', 'HEAD')
    if (-not $originalHead) { Stop-Update 'Could not inspect the current commit.' }

    Write-Host "Fetching $remote ..."
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $start.FileName = (Get-Command git -CommandType Application | Select-Object -First 1).Source
    $start.Arguments = "fetch --quiet --prune -- `"$remote`""
    $start.WorkingDirectory = $root
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    # Never block startup on a credential prompt.
    $start.EnvironmentVariables['GIT_TERMINAL_PROMPT'] = '0'
    $start.EnvironmentVariables['GCM_INTERACTIVE'] = 'Never'
    $process = [Diagnostics.Process]::Start($start)
    $null = $process.StandardOutput.ReadToEndAsync()
    $null = $process.StandardError.ReadToEndAsync()
    if (-not $process.WaitForExit(30000)) {
        # Kill the whole fetch tree: git may have spawned transport or credential helpers.
        try { & (Join-Path $env:SystemRoot 'System32\taskkill.exe') /PID $process.Id /T /F *> $null } catch { }
        try { if (-not $process.HasExited) { $process.Kill() } } catch { }
        Stop-Update 'Fetch timed out after 30 seconds (no network?).'
    }
    if ($process.ExitCode -ne 0) { Stop-Update 'Fetch failed (no network, or sign-in needed).' }

    Assert-Safe
    if ((Git-Text @('symbolic-ref', '--quiet', '--short', 'HEAD')) -ne 'main' -or
        (Git-Text @('rev-parse', 'HEAD')) -ne $originalHead) {
        Stop-Update 'Branch or commit changed during fetch.'
    }
    $counts = Git-Text @('rev-list', '--left-right', '--count', 'HEAD...@{upstream}')
    if ($counts -notmatch '^(\d+)\s+(\d+)$') { Stop-Update 'Could not compare main with its upstream.' }
    $ahead = [int]$Matches[1]; $behind = [int]$Matches[2]
    if ($ahead -gt 0) { Stop-Update "Local main has $ahead unpushed commit(s) and is $behind behind. Sync it manually." }
    if ($behind -eq 0) { Write-Host 'Already up to date.'; exit 0 }
    Write-Host "Updating main by $behind commit(s)..."
    & git merge --ff-only --quiet '@{upstream}'
    if ($LASTEXITCODE -ne 0) { Stop-Update 'Fast-forward failed. Run git status to see why.' }
    Write-Host "Updated to $(Git-Text @('rev-parse', '--short', 'HEAD'))."
    exit 0
} catch {
    Stop-Update "Unexpected error: $($_.Exception.Message)"
}
