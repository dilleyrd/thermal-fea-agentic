<#
.SYNOPSIS
  Start the ThermalFEA Workbench and open your local studies. Offline unless -Live is given.
.DESCRIPTION
  Uses the repository virtual environment, the loopback address and the scripted offline
  assistant (no network, no API key). Studies are kept in one stable per-user folder outside
  the repository, so starting this script again always shows the same studies.
.PARAMETER StudiesRoot
  Another studies folder, for example a disposable one for a walkthrough or a test. The
  script prints the line to paste in a second PowerShell window before solving there.
.PARAMETER Model
  Also serve this .tfea model in the read-only viewer (it never becomes editable).
.PARAMETER Study
  Also serve this .tfstudy folder in the read-only viewer (it never becomes editable).
.PARAMETER Live
  Use OpenRouter instead of the scripted assistant. Needs OPENROUTER_API_KEY in this window.
  Nothing is sent until you choose a model profile, approve what is shared and ask a question.
.PARAMETER LiveBudget
  With -Live: a budget folder whose ceiling the server enforces before every paid call.
.EXAMPLE
  .\scripts\workbench.ps1
.EXAMPLE
  .\scripts\workbench.ps1 -Live
.EXAMPLE
  .\scripts\workbench.ps1 -StudiesRoot "$env:TEMP\tfea-walkthrough" -Port 8790
#>
[CmdletBinding()]
param([string]$StudiesRoot, [int]$Port = 8765, [switch]$NoOpen, [string]$Model, [string]$Study, [switch]$Live, [string]$LiveBudget)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) { throw "The virtual environment was not found: $python" }
$entry = "http://127.0.0.1:$Port/study.html"
$busy = Get-NetTCPConnection -State Listen -LocalAddress 127.0.0.1 -LocalPort $Port -ErrorAction SilentlyContinue
if ($busy) {
  Write-Host "Port $Port is already in use. If the Workbench is running, open $entry"
  Write-Host "Otherwise start with another port, for example: -Port $($Port + 1)"
  exit 1
}
if (-not $StudiesRoot -and $env:THERMALFEA_STUDIES_ROOT) { $StudiesRoot = $env:THERMALFEA_STUDIES_ROOT }
if ($LiveBudget -and -not $Live) { throw "-LiveBudget needs -Live." }
if ($Live -and -not $env:OPENROUTER_API_KEY) { throw "-Live needs OPENROUTER_API_KEY in this PowerShell window." }
$mode = if ($Live) { "--live" } else { "--live-fixture" }
$opts = @("-m", "thermalfea.study.workbench", "--serve", "--studies", $mode, "--port", "$Port")
if ($LiveBudget) { $opts += @("--live-budget", (Resolve-Path -LiteralPath $LiveBudget).Path) }
if ($Model) { $opts += @("--model", (Resolve-Path -LiteralPath $Model).Path) }
elseif ($Study) { $opts += @("--study", (Resolve-Path -LiteralPath $Study).Path) }
if ($StudiesRoot) {
  $StudiesRoot = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($StudiesRoot)
  New-Item -ItemType Directory -Force -Path $StudiesRoot | Out-Null
  $opts += @("--studies-root", $StudiesRoot)
  Write-Host "To solve a study from this folder, first paste this line in the second PowerShell window:"
  Write-Host ('$env:THERMALFEA_STUDIES_ROOT = ''' + $StudiesRoot.Replace("'", "''") + "'") -ForegroundColor Cyan
}
if ($NoOpen) { $opts += "--no-open" }
if (-not $env:QT_QPA_PLATFORM) { $env:QT_QPA_PLATFORM = "offscreen" }
if (-not $env:MPLBACKEND) { $env:MPLBACKEND = "Agg" }
Write-Host "Local studies: $entry   (Ctrl+C stops the server)"
Push-Location $repo
try { & $python @opts; exit $LASTEXITCODE } finally { Pop-Location }
