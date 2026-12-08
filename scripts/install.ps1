param([switch]$DryRun)
$ErrorActionPreference = 'Stop'

function Test-PythonVersion($Command, $Prefix) {
    try {
        & $Command @Prefix -c "import sys; raise SystemExit(0 if sys.version_info >= (3,11) else 1)" *> $null
        return $LASTEXITCODE -eq 0
    } catch { return $false }
}

$Python = $null
$Prefix = @()
$Candidates = @(
    [pscustomobject]@{ Name = 'py'; Prefix = @('-3') },
    [pscustomobject]@{ Name = 'python3'; Prefix = @() },
    [pscustomobject]@{ Name = 'python'; Prefix = @() }
)
foreach ($Candidate in $Candidates) {
    $Command = Get-Command $Candidate.Name -ErrorAction SilentlyContinue
    if ($Command -and (Test-PythonVersion $Candidate.Name $Candidate.Prefix)) {
        $Python = $Candidate.Name
        $Prefix = $Candidate.Prefix
        break
    }
}
if (-not $Python) { throw 'ProjectMind needs Python 3.11 or newer. Install Python 3.11+ and retry.' }

$AppDir = Join-Path $env:LOCALAPPDATA 'ProjectMind'
$Venv = Join-Path $AppDir 'venv'
$ShimDir = Join-Path $AppDir 'bin'
$Shim = Join-Path $ShimDir 'projectmind.cmd'
$Marker = Join-Path $AppDir 'install-method'
$Pipx = Get-Command pipx -ErrorAction SilentlyContinue
if ($Pipx) {
    $Installed = $false
    try { $Installed = ((pipx list --json | ConvertFrom-Json).venvs.PSObject.Properties.Name -contains 'projectmind-cli') } catch { }
    $Action = if ($Installed) { 'pipx upgrade projectmind-cli' } else { 'pipx install projectmind-cli' }
    Write-Output "Plan: use Python $Python $($Prefix -join ' '); run $Action."
    if ($DryRun) { Write-Output 'Dry run: no files were changed.'; exit 0 }
    $env:PIPX_DEFAULT_PYTHON = (Get-Command $Python).Source
    if ($Installed) { pipx upgrade projectmind-cli } else { pipx install projectmind-cli }
    New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
    Set-Content -Path $Marker -Value 'pipx' -NoNewline
    exit 0
}

if ((Test-Path $AppDir) -and (-not (Test-Path (Join-Path $Venv 'Scripts/python.exe')))) {
    throw "Cannot use $AppDir: it exists but is not a ProjectMind virtual environment. Move it aside and retry."
}
$ExistingShim = Test-Path $Shim
if ($ExistingShim -and ((Get-Content -Raw $Shim) -notlike "*$Venv*")) {
    throw "Cannot replace $Shim because it is not this installer's ProjectMind shim. Move it aside and retry."
}
$Action = if (Test-Path (Join-Path $Venv 'Scripts/python.exe')) { "upgrade the existing environment at $Venv" } else { "create a virtual environment at $Venv" }
Write-Output "Plan: use Python $Python; $Action; install projectmind-cli from PyPI; create command shim at $Shim."
if ($DryRun) { Write-Output 'Dry run: no files were changed.'; exit 0 }

New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
if (-not (Test-Path (Join-Path $Venv 'Scripts/python.exe'))) { & $Python @Prefix -m venv $Venv }
$VenvPython = Join-Path $Venv 'Scripts/python.exe'
& $VenvPython -m pip install --upgrade projectmind-cli
New-Item -ItemType Directory -Force -Path $ShimDir | Out-Null
Set-Content -Path $Shim -Value "@echo off`r`n`"$VenvPython`" -m projectmind %*`r`n" -Encoding ASCII
Set-Content -Path $Marker -Value 'venv' -NoNewline
Write-Output "Installed. Upgrade with: $VenvPython -m pip install --upgrade projectmind-cli"
Write-Output "Uninstall with: powershell -ExecutionPolicy Bypass -File scripts/uninstall.ps1"
if (($env:PATH -split ';') -notcontains $ShimDir) {
    Write-Output "PATH advice: add $ShimDir to your user PATH in Windows Settings, then open a new terminal."
}
