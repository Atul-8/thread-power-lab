#!/usr/bin/env pwsh
# Run a command inside the DEDICATED WSL build distro (never the default Ubuntu-26.04).
# Usage:  ./tools/build/wslx.ps1 'cd ~/tpl-wsl && idf.py --version'
# The distro name is fixed here on purpose: two WSL distros exist and only one is set up for compiling.
param([Parameter(Mandatory = $true, ValueFromRemainingArguments = $true)][string[]]$Command)

$ErrorActionPreference = 'Stop'
$distro = 'Ubuntu_26.04__CompileWork'
$line = ($Command -join ' ')

$list = (& wsl.exe -l -q) | ForEach-Object { $_.Trim().TrimEnd([char]0) } | Where-Object { $_ }
if ($list -notcontains $distro) {
    Write-Error "WSL distro '$distro' not found. Installed: $($list -join ', ')"
    exit 2
}

& wsl.exe -d $distro -e bash -lc $line
exit $LASTEXITCODE
