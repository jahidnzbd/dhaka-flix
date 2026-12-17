# Dhaka Flix - rescan the movie server and publish the updated catalogue.
# Called hourly by the scheduled task "DhakaFlix Catalog Update", or run by hand.

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$env:PYTHONIOENCODING = 'utf-8'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$logDir = Join-Path $root 'logs'
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
$log = Join-Path $logDir 'update.log'

function Write-Log($m) {
    $line = "[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m
    Add-Content -Path $log -Value $line -Encoding UTF8
}

try {
    Write-Log 'scan start'

    $scan = & python scan.py --out docs --quiet 2>&1
    if ($LASTEXITCODE -ne 0) { throw "scan failed: $($scan | Out-String)" }
    Write-Log ("scan: " + ($scan | Out-String).Trim())

    $changes = & git status --porcelain docs
    if (-not $changes) {
        Write-Log 'no changes'
        exit 0
    }

    $count = (& python -c "import json;print(json.load(open('docs/movies.json',encoding='utf-8'))['count'])").Trim()
    & git add docs
    if ($LASTEXITCODE -ne 0) { throw 'git add failed' }

    & git commit -m "catalogue: $count titles ($(Get-Date -Format 'yyyy-MM-dd HH:mm'))" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'git commit failed' }

    $push = & git push origin main 2>&1
    if ($LASTEXITCODE -ne 0) { throw "git push failed: $($push | Out-String)" }

    Write-Log "published: $count titles"
}
catch {
    Write-Log ("ERROR: " + $_.Exception.Message)
    exit 1
}

