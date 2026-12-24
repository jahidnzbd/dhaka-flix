# Dhaka Flix - rescan the movie server and publish the updated catalogue.
# Called hourly by the scheduled task "DhakaFlix Catalog Update", or run by hand.

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$env:PYTHONIOENCODING = 'utf-8'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

# A scheduled task starts with a bare environment. On this PC git is not in the
# machine PATH, and a credential prompt would hang the task forever, so fix both
# before anything runs.
$env:GIT_TERMINAL_PROMPT = '0'
$env:GCM_INTERACTIVE = 'never'

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    $cands = @('C:\Program Files\Git\cmd', (Join-Path $env:LOCALAPPDATA 'Programs\Git\cmd'))
    $pre = Join-Path $env:APPDATA 'Accio\pre-install'
    if (Test-Path $pre) {
        $cands += Get-ChildItem $pre -Directory -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending |
            ForEach-Object { Join-Path $_.FullName 'git\cmd' }
    }
    foreach ($d in $cands) {
        if (Test-Path (Join-Path $d 'git.exe')) { $env:Path = "$d;$env:Path"; break }
    }
}
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    $cands = @('C:\Program Files\Python314', 'C:\Program Files\Python312', 'D:\python')
    $pre = Join-Path $env:APPDATA 'Accio\pre-install'
    if (Test-Path $pre) {
        $cands += Get-ChildItem $pre -Directory -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending |
            ForEach-Object { Join-Path $_.FullName 'python' }
    }
    foreach ($d in $cands) {
        if (Test-Path (Join-Path $d 'python.exe')) { $env:Path = "$d;$env:Path"; break }
    }
}

$logDir = Join-Path $root 'logs'
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
$log = Join-Path $logDir 'update.log'

function Write-Log($m) {
    $line = "[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m
    Add-Content -Path $log -Value $line -Encoding UTF8
}

# Run a native command and capture stdout+stderr without PowerShell turning
# git's stderr progress lines into a terminating error.
function Invoke-Native([string]$exe, [string[]]$argv) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & $exe @argv 2>&1 | Out-String
        return @{ code = $LASTEXITCODE; out = $out.Trim() }
    }
    finally { $ErrorActionPreference = $prev }
}

try {
    Write-Log 'scan start'

    $scan = Invoke-Native 'python' @('scan.py', '--out', 'docs', '--quiet')
    Write-Log ("scan: " + $scan.out)
    if ($scan.code -eq 3) {
        Write-Log 'server returned an incomplete list - previous catalogue kept'
        exit 0
    }
    if ($scan.code -ne 0) { throw "scan failed (exit $($scan.code))" }

    # live TV shelf (BAS Network / BDIX). Failing here must not block the movie catalogue.
    $live = Invoke-Native 'python' @('live.py')
    Write-Log ("live: " + ($live.out -replace "`r?`n", ' | '))
    $circ = Invoke-Native 'python' @('circle.py')
    Write-Log ("circle: " + ($circ.out -replace "`r?`n", ' | '))

    # public M3U playlists (Toffee, Willow, SonyLIV, AynaOTT ...). Their signed
    # links expire, so this one has to run every hour, not with the heavy crawls.
    $pl = Invoke-Native 'python' @('playlists.py')
    Write-Log ("playlists: " + ($pl.out -replace "`r?`n", ' | '))

    # the two BDIX catalogues are heavy crawls: refresh them when they are 6 h old
    # (an "hour % 6" test silently skipped whole days when the task ran at :02 past)
    $stale = $true
    try {
        $ciFile = Join-Path $PSScriptRoot 'docs/circle-items.json'
        if (Test-Path $ciFile) {
            $gen = (Get-Content $ciFile -Raw -Encoding UTF8 | ConvertFrom-Json).generatedAt
            if ($gen) {
                $age = (New-TimeSpan -Start ([datetimeoffset]::Parse($gen)) -End ([datetimeoffset]::UtcNow)).TotalHours
                $stale = ($age -ge 6)
                Write-Log ("catalogue age: {0:N1} h" -f $age)
            }
        }
    } catch { $stale = $true }
    if ($stale) {
        $ci = Invoke-Native 'python' @('circle_catalog.py', '1200')
        Write-Log ("circle catalogue: " + ($ci.out -replace "`r?`n", ' | '))
        $ct = Invoke-Native 'python' @('ctg_catalog.py', '12')
        Write-Log ("ctg catalogue: " + ($ct.out -replace "`r?`n", ' | '))
        # one category row per Circle FTP folder (walks folder -> year -> movie)
        $cf = Invoke-Native 'python' @('circle_folders.py', '150', '3')
        Write-Log ("circle folders: " + ($cf.out -replace "`r?`n", ' | '))
        $cp = Invoke-Native 'python' @('circle_posters.py', '240')
        Write-Log ("circle posters: " + ($cp.out -replace "`r?`n", ' | '))
        # the other BDIX movie servers, one TV tab each (per-server cache keeps it cheap)
        $sv = Invoke-Native 'python' @('srv_scan.py', '--depth', '5', '--workers', '20', '--cap-per-cat', '800')
        Write-Log ("servers: " + ($sv.out -replace "`r?`n", ' | '))
        $ix = Invoke-Native 'python' @('srv_index.py')
        Write-Log ("server index: " + ($ix.out -replace "`r?`n", ' | '))
        # poster URLs (IMDb) for titles that have no artwork of their own - cached
        $plo = Invoke-Native 'python' @('poster_lookup.py')
        Write-Log ("poster lookup: " + ($plo.out -replace "`r?`n", ' | '))
        # one playlist with live TV + every movie server, for OTT Navigator
        $ot = Invoke-Native 'python' @('ott_playlist.py')
        Write-Log ("ott playlist: " + ($ot.out -replace "`r?`n", ' | '))
    }

    $changes = Invoke-Native 'git' @('status', '--porcelain', 'docs')
    if (-not $changes.out) {
        Write-Log 'no changes'
        exit 0
    }

    $count = (Invoke-Native 'python' @('-c', "import json;print(json.load(open('docs/movies.json',encoding='utf-8'))['count'])")).out
    $null = Invoke-Native 'git' @('add', 'docs')
    $commit = Invoke-Native 'git' @('commit', '-m', "catalogue: $count titles ($(Get-Date -Format 'yyyy-MM-dd HH:mm'))")
    if ($commit.code -ne 0) { throw "commit failed: $($commit.out)" }

    $push = Invoke-Native 'git' @('push', 'origin', 'main')
    if ($push.code -ne 0) { throw "push failed: $($push.out)" }

    Write-Log "published: $count titles"
}
catch {
    Write-Log ("ERROR: " + $_.Exception.Message)
    exit 1
}
