param(
  [switch]$Local
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Port = if ($env:TAKTVIEW_PORT) { $env:TAKTVIEW_PORT } else { "8000" }
$Url = "http://localhost:$Port"

New-Item -ItemType Directory -Force -Path "data", "data\media", "models" | Out-Null

function Test-Docker {
  try {
    docker compose version | Out-Null
    return $true
  } catch {
    return $false
  }
}

function Wait-Health {
  for ($i = 0; $i -lt 60; $i++) {
    try {
      $response = Invoke-WebRequest -Uri "$Url/api/health" -UseBasicParsing -TimeoutSec 2
      if ($response.StatusCode -eq 200) { return }
    } catch {
      Start-Sleep -Seconds 1
    }
  }
  throw "Taktview did not become ready. Check the logs and try again."
}

function Show-LoginHint {
  Write-Host ""
  Write-Host "Taktview is ready."
  Write-Host "Open this address in your browser:"
  Write-Host "  $Url"
  Write-Host ""
  Write-Host "On first open, log in with the one-time username and password below."
  Write-Host "Then set your own password. This takes about 10 seconds."
  if (Test-Path "data\initial-admin.txt") {
    Write-Host ""
    Write-Host "First-login details (also saved in data\initial-admin.txt):"
    Get-Content "data\initial-admin.txt" | ForEach-Object { Write-Host "  $_" }
  } else {
    Write-Host "If you already changed the password, use the password you chose."
  }
}

if (-not $Local -and (Test-Docker)) {
  Write-Host "Starting Taktview with Docker..."
  docker compose up --build -d
  Wait-Health
  Show-LoginHint
  exit 0
}

if (-not $Local) {
  Write-Host "Docker was not found."
  Write-Host "Install Docker Desktop from https://docs.docker.com/get-docker/"
  Write-Host "Or run: .\install.ps1 -Local"
}

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) {
  Write-Host "Python 3 is missing. Install Python 3.11 or newer from https://www.python.org/downloads/"
  exit 1
}

Write-Host "Starting Taktview with a local Python environment..."
if (-not (Test-Path ".venv")) {
  python -m venv .venv
}
& .\.venv\Scripts\Activate.ps1
python -m pip install -q -e .
if (-not (Test-Path "data\config.yaml")) {
  Copy-Item "config.example.yaml" "data\config.yaml"
}
$env:TAKTVIEW_CONFIG = Join-Path $Root "data\config.yaml"
$env:TAKTVIEW_PORT = $Port
Start-Process -FilePath "python" -ArgumentList "-m", "taktview" -WindowStyle Hidden
Wait-Health
Show-LoginHint
