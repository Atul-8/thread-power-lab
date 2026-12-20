param(
    [Parameter(Mandatory = $true)][string]$Exp,
    [string]$Log = '',
    [int]$Attempts = 15
)
# Restart a power capture if the transport process dies mid-window.
# The vendored monitor resumes the last unfinished session when invoked without --name,
# so consecutive attempts accumulate into ONE session instead of restarting it.
$ErrorActionPreference = 'Continue'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
if (-not $Log) { $Log = Join-Path $root ".tmp\capture-$Exp.log" }
$work = Join-Path $root 'tools\power-bench'
Set-Location $work

for ($i = 1; $i -le $Attempts; $i++) {
    Add-Content -LiteralPath $Log -Encoding UTF8 -Value "=== attempt $i $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ==="
    $tmp = Join-Path $env:TEMP "capture-attempt-$i.txt"
    & python -m powerbench.cli capture --exp $Exp --ad-hoc --meter iotpower_cc --archive-hz 100 --warmup 60 --window 1800 *> $tmp
    $rc = $LASTEXITCODE
    if (Test-Path $tmp) { Get-Content -LiteralPath $tmp | Add-Content -LiteralPath $Log -Encoding UTF8; Remove-Item $tmp -Force }
    Add-Content -LiteralPath $Log -Encoding UTF8 -Value "=== attempt $i rc=$rc $(Get-Date -Format 'HH:mm:ss') ==="
    if ($rc -eq 0) { break }
    Start-Sleep -Seconds 3
}
Add-Content -LiteralPath $Log -Encoding UTF8 -Value "=== wrapper done $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ==="
