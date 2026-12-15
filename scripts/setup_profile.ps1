# Adds a `codepilot` function to your PowerShell $PROFILE so `codepilot` works from any project directory.
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Warning "Virtual environment Python not found at $VenvPython. Run scripts\install.ps1 first."
}

$ProfileDir = Split-Path -Parent $PROFILE
if ($ProfileDir -and -not (Test-Path $ProfileDir)) {
    New-Item -ItemType Directory -Path $ProfileDir -Force | Out-Null
}
if (-not (Test-Path $PROFILE)) {
    New-Item -ItemType File -Path $PROFILE -Force | Out-Null
}

$Current = Get-Content -Path $PROFILE -Raw -ErrorAction SilentlyContinue
if ($Current -and $Current -match "(?m)^\s*function\s+codepilot\b") {
    Write-Host "PowerShell profile already defines 'function codepilot' at $PROFILE (no changes made)."
    exit 0
}

$Snippet = @"

# Added by CodePilot (https://github.com/KrishnaWalia/codepilot)
function codepilot {
    & "$VenvPython" -m codepilot @args
}
"@
Add-Content -Path $PROFILE -Value $Snippet -Encoding UTF8
Write-Host "Added 'function codepilot' to $PROFILE"
Write-Host "Reload your profile with: . `$PROFILE"
