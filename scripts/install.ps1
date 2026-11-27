# Creates a virtual environment and installs CodePilot from https://github.com/KrishnaWalia/codepilot.git
$ErrorActionPreference = "Stop"
if (Get-Command py -ErrorAction SilentlyContinue) {
    py -3.12 -m venv .venv
} else {
    python -m venv .venv
}
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -e .
Write-Host "Installed. Activate with: .\.venv\Scripts\Activate.ps1  then run: codepilot setup"
