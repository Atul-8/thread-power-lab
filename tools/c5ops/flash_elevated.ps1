# Elevated one-shot: bring the C5's USB port (COM56) back (PnP enable) and flash the C5, logging everything.
#
# PnP disable/enable needs administrator rights, so this file is meant to be launched via
# Start-Process -Verb RunAs (the user accepts one UAC prompt). It writes .tmp\flash_elevated.log
# so progress can be followed without capturing the elevated console.
# The PnP device is auto-discovered from USB\VID_303A&PID_1001&MI_00\* unless -Instance is given.
param(
    [Parameter(Mandatory = $true)][string]$ImageDir,
    [string]$Instance = '',
    [string]$Port = 'COM56'
)

$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if (-not $Instance) {
    $device = Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue |
        Where-Object { $_.InstanceId -like 'USB\VID_303A&PID_1001&MI_00\*' } |
        Select-Object -First 1
    if (-not $device) {
        throw 'No present PnP device matches USB\VID_303A&PID_1001&MI_00\*; pass -Instance <InstanceId>.'
    }
    $Instance = $device.InstanceId
}
$log = Join-Path $root '.tmp\flash_elevated.log'
function Log($message) {
    $line = "{0} {1}" -f (Get-Date -Format 'HH:mm:ss'), $message
    Add-Content -Path $log -Value $line
    Write-Host $line
}

Set-Location $root
Set-Content -Path $log -Value "=== elevated flash: $ImageDir ==="

Log 'hold BOOT + pulse RESET'
python tools\c5ops\flash.py --s3-cmd 'hold 1' | Out-Null
python tools\c5ops\flash.py --s3-cmd 'reset' | Out-Null
Start-Sleep -Seconds 2

Log 'PnP disable / enable'
pnputil /disable-device "$Instance" | Out-Host
Start-Sleep -Seconds 1
pnputil /enable-device "$Instance" | Out-Host
Start-Sleep -Seconds 3

Log 'write image'
$flashArgs = Join-Path $ImageDir 'flash_args'
$pairs = Get-Content $flashArgs | Where-Object { $_.Trim() } | ForEach-Object { $_.Trim() -split '\s+', 2 }
$argList = @('--chip', 'esp32c5', '-p', $Port, '-b', '115200', '--no-stub', '--before', 'no-reset', '--after', 'no-reset', 'write-flash')
foreach ($pair in $pairs) {
    $argList += $pair[0]
    $argList += (Join-Path $ImageDir $pair[1])
}
& python -m esptool @argList 2>&1 | Tee-Object -FilePath $log -Append
$rc = $LASTEXITCODE

Log "release BOOT + reset"
python tools\c5ops\flash.py --s3-cmd 'rel 1' | Out-Null
python tools\c5ops\flash.py --s3-cmd 'reset' | Out-Null

Log ("esptool rc={0}" -f $rc)
if ($rc -eq 0) { Log 'DONE_OK' } else { Log 'DONE_FAILED' }
