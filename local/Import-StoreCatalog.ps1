param([string]$Snapshot, [string]$DocumentsDirectory, [string]$VersionManifestPath,
      [string]$ComposeProject, [string]$ReviewEnvFile, [string]$EvidenceDirectory)
. (Join-Path $PSScriptRoot 'Local-Environment.ps1')
Set-StoreCatalogReviewTarget $ComposeProject $ReviewEnvFile $EvidenceDirectory
if (-not $Snapshot) { $Snapshot = Join-Path $RepoDir 'resources\store-catalog\records.json' }
$catalogTool = Join-Path $RepoDir 'scripts\store_catalog.py'
New-Item -ItemType Directory -Path $LogsDir -Force | Out-Null
$importId = [guid]::NewGuid().ToString('N')
$sql = Join-Path $LogsDir "store-catalog-$importId.sql"
$remote = "/tmp/store-catalog-$importId.sql"
$report = Join-Path $LogsDir 'catalog-coverage.json'
$effectivePath = Join-Path $LogsDir "store-effective-$importId.json"
$manifestPath = if ($VersionManifestPath) { $VersionManifestPath } else { Join-Path $LogsDir "catalogue-version-$importId.json" }
$lock = Enter-StoreCatalogImportLock
try {
    $options = @($Snapshot, '--sql', $sql, '--report', $report, '--emit-effective-snapshot')
    & python $catalogTool @options
    if ($LASTEXITCODE -ne 0) { throw 'Catalogue validation failed.' }
    Initialize-LocalCredentials
    Invoke-SpecAgentCompose cp $sql "postgres:$remote"
    try {
        $effective = Invoke-SpecAgentCompose exec -T postgres psql -X -U postgres -d store_agent -v ON_ERROR_STOP=1 --single-transaction -Atq -f $remote
    } finally {
        Invoke-SpecAgentCompose exec -T postgres rm -f $remote
    }
    [IO.File]::WriteAllBytes($effectivePath, [Convert]::FromBase64String([string]$effective))
    $versionOptions = @($Snapshot, '--effective-snapshot', $effectivePath, '--manifest', $manifestPath)
    if ($DocumentsDirectory) { $versionOptions += @('--docs', $DocumentsDirectory) }
    & python $catalogTool @versionOptions | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Failed to prepare effective catalogue versions.' }
} finally {
    try {
        foreach ($file in @($sql, $effectivePath)) {
            if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file }
        }
    } finally {
        $lock.ReleaseMutex()
        $lock.Dispose()
    }
}
Write-Host "Catalogue imported. Coverage: $report"
Write-Host "Effective catalogue document manifest: $manifestPath"
