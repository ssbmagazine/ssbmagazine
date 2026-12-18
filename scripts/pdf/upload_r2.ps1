# Sync public/issues-web to Cloudflare R2 (S3-compatible).
#
# One-time:
#   1. Create R2 bucket + API token with Object Read & Write
#   2. Set env vars below (or a .env you source locally — never commit)
#
#   $env:AWS_ACCESS_KEY_ID="..."
#   $env:AWS_SECRET_ACCESS_KEY="..."
#   $env:R2_ACCOUNT_ID="..."
#   $env:R2_BUCKET="ssbmagazine-pdfs"
#
# Then:
#   powershell -File scripts/pdf/upload_r2.ps1
#   powershell -File scripts/pdf/upload_r2.ps1 -Years 2002,2003

param(
  [string]$Bucket = $env:R2_BUCKET,
  [string]$AccountId = $env:R2_ACCOUNT_ID,
  [string[]]$Years = @()
)

$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$Web = Join-Path $Root "public\issues-web"

if (-not $Bucket) { $Bucket = "ssbmagazine-pdfs" }
if (-not $AccountId) { throw "Set R2_ACCOUNT_ID" }
if (-not (Test-Path $Web)) { throw "Missing $Web — run process_batch.py first" }

$endpoint = "https://$AccountId.r2.cloudflarestorage.com"
$count = 0

Get-ChildItem $Web -Recurse -Filter *.pdf | Sort-Object FullName | ForEach-Object {
  $rel = $_.FullName.Substring($Web.Length).TrimStart("\", "/")
  $year = $rel.Split([char[]]@("\", "/"))[0]
  if ($Years.Count -gt 0 -and $Years -notcontains $year) { return }
  $key = "issues/" + ($rel -replace "\\", "/")
  Write-Host "put $key"
  aws s3 cp $_.FullName "s3://$Bucket/$key" --endpoint-url $endpoint | Out-Null
  $count++
}

Write-Host "Uploaded $count objects to $Bucket"
