param([switch]$DryRun)
$ErrorActionPreference = 'Stop'
$AppDir = Join-Path $env:LOCALAPPDATA 'ProjectMind'
$Venv = Join-Path $AppDir 'venv'
$ShimDir = Join-Path $AppDir 'bin'
$Shim = Join-Path $ShimDir 'projectmind.cmd'
$Marker = Join-Path $AppDir 'install-method'
$Method = if (Test-Path $Marker) { (Get-Content -Raw $Marker).Trim() } else { '' }
$Pipx = Get-Command pipx -ErrorAction SilentlyContinue

if (($Method -eq 'pipx') -or ((-not $Method) -and $Pipx -and ((pipx list --json | ConvertFrom-Json).venvs.PSObject.Properties.Name -contains 'projectmind-cli'))) {
    Write-Output 'Plan: run pipx uninstall projectmind-cli.'
    if ($DryRun) { exit 0 }
    pipx uninstall projectmind-cli
    Remove-Item $Marker -ErrorAction SilentlyContinue
    if (Test-Path $AppDir) { Remove-Item $AppDir -Force -ErrorAction SilentlyContinue }
    exit 0
}

if (Test-Path $Venv) {
    if ((Test-Path $Shim) -and ((Get-Content -Raw $Shim) -notlike "*$Venv*")) {
        throw "Refusing to remove $Shim because it does not point to $Venv."
    }
    Write-Output "Plan: remove $Venv and the ProjectMind command shim at $Shim."
    if ($DryRun) { exit 0 }
    if (Test-Path $Shim) { Remove-Item $Shim -Force }
    Remove-Item $Venv -Recurse -Force
    Remove-Item $Marker -ErrorAction SilentlyContinue
    if (Test-Path $ShimDir) { Remove-Item $ShimDir -Force -ErrorAction SilentlyContinue }
    if (Test-Path $AppDir) { Remove-Item $AppDir -Force -ErrorAction SilentlyContinue }
    exit 0
}

throw 'No ProjectMind pipx installation or installer-managed virtual environment was found. For other installs use: python -m pip uninstall projectmind-cli'
