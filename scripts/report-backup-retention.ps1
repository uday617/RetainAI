param(
    [Parameter(Mandatory = $true)]
    [ValidateRange(1, 3650)]
    [int]$RetentionDays
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$backupDirectory = Join-Path $projectRoot "backups"

Write-Output "Retention report only; no backup files will be deleted."
Write-Output "Review window: $RetentionDays days"

if (-not (Test-Path -LiteralPath $backupDirectory -PathType Container)) {
    Write-Output "No backup directory exists yet: $backupDirectory"
    exit 0
}

$backups = @(Get-ChildItem -LiteralPath $backupDirectory -Filter "retainai_*.dump" -File)
if ($backups.Count -eq 0) {
    Write-Output "No RetainAI backup archives were found."
    exit 0
}

$cutoff = [DateTime]::UtcNow.AddDays(-$RetentionDays)
$olderThanPolicy = @($backups | Where-Object { $_.LastWriteTimeUtc -lt $cutoff })
$newest = $backups | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
$oldest = $backups | Sort-Object LastWriteTimeUtc | Select-Object -First 1
$totalBytes = ($backups | Measure-Object -Property Length -Sum).Sum

Write-Output "Archives: $($backups.Count); total size: $([Math]::Round($totalBytes / 1MB, 2)) MiB"
Write-Output "Newest archive timestamp: $($newest.LastWriteTimeUtc.ToString('o'))"
Write-Output "Oldest archive timestamp: $($oldest.LastWriteTimeUtc.ToString('o'))"
if ($olderThanPolicy.Count -gt 0) {
    Write-Warning "$($olderThanPolicy.Count) archive(s) are older than the review window. Review them manually; no files were removed."
}
else {
    Write-Output "No archives are older than the review window."
}
