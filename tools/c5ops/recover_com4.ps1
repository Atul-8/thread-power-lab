# Recover the C5's USB port and flash the C5, for use from an ELEVATED shell.
#
# The sleepy firmware powers the USB-Serial-JTAG PHY down, so the host keeps a wedged "COM56" node
# that neither pyserial nor esptool can configure (WinError 31). PnP disable/enable is the fix, but
# it needs administrator rights, which the current shell does not have. Run this file as admin:
#
#   Right-click -> Run with PowerShell (as administrator), or from an elevated PowerShell:
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\c5ops\recover_com4.ps1 -ImageDir experiments\esphome-d-mtd160-p1s\.esphome\build\esphome-d-mtd160-p1s\build
#   The USB device is auto-discovered from USB\VID_303A&PID_1001&MI_00\* unless -Instance is given.
#
# Sequence: hold BOOT via the S3 controller -> pulse RESET (ROM download mode, `dl 1500` is the
# one-shot equivalent) -> PnP cycle the C5 port -> write the image -> release BOOT -> reset.
param(
    [Parameter(Mandatory = $true)][string]$ImageDir,
    [string]$Instance = '',
    [string]$Port = 'COM56'
)

$ErrorActionPreference = 'Stop'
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
Set-Location $root

Write-Host '1) hold BOOT + pulse RESET (ROM download mode)'
python tools\c5ops\flash.py --s3-cmd 'hold 1'
python tools\c5ops\flash.py --s3-cmd 'reset'
Start-Sleep -Seconds 2

Write-Host '2) PnP disable/enable the USB serial device'
pnputil /disable-device "$Instance" | Out-Host
Start-Sleep -Seconds 1
pnputil /enable-device "$Instance" | Out-Host
Start-Sleep -Seconds 3

Write-Host '3) write the image'
$flashArgs = Join-Path $ImageDir 'flash_args'
if (-not (Test-Path $flashArgs)) {
    throw "flash_args not found under $ImageDir"
}
$pairs = Get-Content $flashArgs | Where-Object { $_.Trim() } | ForEach-Object { $_.Trim() -split '\s+', 2 }
$argList = @('--chip', 'esp32c5', '-p', $Port, '-b', '115200', '--no-stub', '--before', 'no-reset', '--after', 'no-reset', 'write-flash')
foreach ($pair in $pairs) {
    $argList += $pair[0]
    $argList += (Join-Path $ImageDir $pair[1])
}
Push-Location $ImageDir
& python -m esptool @argList
$rc = $LASTEXITCODE
Pop-Location

Write-Host '4) release BOOT + reset'
python tools\c5ops\flash.py --s3-cmd 'rel 1'
python tools\c5ops\flash.py --s3-cmd 'reset'

if ($rc -ne 0) { throw "esptool failed with $rc" }
Write-Host 'DONE: image written and verified'
