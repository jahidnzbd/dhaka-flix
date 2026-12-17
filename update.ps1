# Dhaka Flix - rescan the movie server and publish the updated catalogue.
# Run manually or let the hourly scheduled task "DhakaFlix Catalog Update" call it.

$ErrorActionPreference = 'Stop'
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
    $out = & python scan.py --out docs --quiet 2>&1
    Write-Log ("scan: " + ($out | Out-String).Trim())

    $changes = & git status --porcelain
    if (-not $changes) {
        Write-Log 'no changes'
        exit 0
    }

    $count = (& python -c "import json;print(json.load(open('docs/movies.json',encoding='utf-8'))['count'])").Trim()
    & git add docs
    & git commit -m "catalogue: $count titles ($(Get-Date -Format 'yyyy-MM-dd HH:mm'))" | Out-Null
    & git push origin main 2>&1 | ForEach-Object { Write-Log ("push: " + $_) }
    Write-Log "done: $count titles"
}
catch {
    Write-Log ("ERROR: " + $_.Exception.Message)
    exit 1
}
