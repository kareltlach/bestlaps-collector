<#
.SYNOPSIS
  Assina digitalmente o BestLapCollector.exe com Authenticode (Publisher: BESTLAPS)
  e copia o executável assinado para frontend/public/downloads/BestLapCollector.exe.

.EXAMPLE
  # Usando certificado .pfx (OV/EV Code Signing):
  .\sign_collector.ps1 -CertPath "C:\certs\bestlaps.pfx" -CertPassword "SUA_SENHA"

.EXAMPLE
  # Usando certificado instalado no repositório do Windows / Token USB EV (thumbprint):
  .\sign_collector.ps1 -Thumbprint "SEU_THUMBPRINT_SHA1"
#>
param(
  [string]$CertPath = "",
  [string]$CertPassword = "",
  [string]$Thumbprint = "",
  [string]$TimestampUrl = "http://timestamp.digicert.com"
)

$ErrorActionPreference = "Stop"
$exePath = Join-Path $PSScriptRoot "dist\BestLapCollector.exe"
$publicExe = Join-Path $PSScriptRoot "..\frontend\public\downloads\BestLapCollector.exe"

if (-not (Test-Path $exePath)) {
  throw "Executável não encontrado em $exePath. Rode primeiro: python -m PyInstaller --noconfirm BestLapCollector.spec"
}

$signtool = Get-Command signtool.exe -ErrorAction SilentlyContinue
if (-not $signtool) {
  $kitBin = Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\bin\*\x64\signtool.exe" -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1
  if ($kitBin) { $signtoolPath = $kitBin.FullName } else { throw "signtool.exe não encontrado. Instale o Windows 10/11 SDK." }
} else {
  $signtoolPath = $signtool.Source
}

if ($CertPath) {
  & $signtoolPath sign /fd SHA256 /f $CertPath /p $CertPassword /tr $TimestampUrl /td SHA256 /d "BESTLAPS Collector" /du "https://bestlaps.vercel.app" $exePath
} elseif ($Thumbprint) {
  & $signtoolPath sign /fd SHA256 /sha1 $Thumbprint /tr $TimestampUrl /td SHA256 /d "BESTLAPS Collector" /du "https://bestlaps.vercel.app" $exePath
} else {
  throw "Informe -CertPath + -CertPassword (arquivo .pfx) ou -Thumbprint (token USB / Windows Cert Store)."
}

& $signtoolPath verify /pa /v $exePath
Copy-Item -Force $exePath $publicExe
Write-Host "BestLapCollector.exe assinado com sucesso e copiado para $publicExe" -ForegroundColor Green
