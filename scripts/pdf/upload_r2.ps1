# Upload public/issues-web to the private R2 bucket with wrangler, keeping
# the issues/YYYY/<slug>.pdf keys. Windows version of upload_r2.sh.
#
# Needs a `wrangler login` session. No R2 access keys are needed: the bucket
# stays private and only the Worker reads it. Run it from worker/ so npx uses
# that folder's wrangler:
#
#   cd worker
#   powershell -File ..\scripts\pdf\upload_r2.ps1
#   powershell -File ..\scripts\pdf\upload_r2.ps1 -Years 2002,2003
#   $env:R2_BUCKET="ssbmagazine-pdfs"   # optional; this is the default

param(
  [string]$Bucket = $env:R2_BUCKET,
  [string[]]$Years = @()
)

$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$Web = Join-Path $Root "public\issues-web"

if (-not $Bucket) { $Bucket = "ssbmagazine-pdfs" }
if (-not (Test-Path $Web)) { throw "Missing $Web - run process_batch.py first" }
if (-not (Get-Command npx -ErrorAction SilentlyContinue)) { throw "npx required for wrangler uploads" }

$count = 0
Get-ChildItem $Web -Recurse -Filter *.pdf | Sort-Object FullName | ForEach-Object {
  $rel = $_.FullName.Substring($Web.Length).TrimStart("\", "/")
  $year = $rel.Split([char[]]@("\", "/"))[0]
  if ($Years.Count -gt 0 -and $Years -notcontains $year) { return }
  $key = "issues/" + ($rel -replace "\\", "/")
  Write-Host "put $key"
  npx --yes wrangler r2 object put "$Bucket/$key" --file="$($_.FullName)" --remote
  if ($LASTEXITCODE -ne 0) { throw "wrangler failed for $key" }
  $count++
}

Write-Host "Uploaded $count objects to $Bucket"
