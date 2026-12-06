$ErrorActionPreference = "Stop"

$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$backupDirectory = Join-Path $projectRoot "backups"
$timestamp = [DateTime]::UtcNow.ToString("yyyyMMddTHHmmssfffZ")
$fileName = "retainai_$timestamp.dump"
$backupPath = Join-Path $backupDirectory $fileName
$partialPath = "$backupPath.partial"
$containerPath = "/tmp/$fileName"

New-Item -ItemType Directory -Path $backupDirectory -Force | Out-Null

if (Test-Path -LiteralPath $backupPath) {
    throw "Refusing to overwrite an existing backup: $backupPath"
}
if (Test-Path -LiteralPath $partialPath) {
    throw "Refusing to overwrite an existing partial backup: $partialPath"
}

function Invoke-Compose {
    param(
        [string[]]$Arguments,
        [switch]$Quiet
    )

    if ($Quiet) {
        & docker compose @Arguments | Out-Null
    }
    else {
        & docker compose @Arguments
    }
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose command failed with exit code $LASTEXITCODE"
    }
}

try {
    Push-Location $projectRoot
    try {
        Invoke-Compose -Arguments @("exec", "-T", "db", "pg_isready", "-U", "retainai", "-d", "retainai")
        Invoke-Compose -Arguments @(
            "exec", "-T", "db", "pg_dump",
            "--username=retainai",
            "--dbname=retainai",
            "--format=custom",
            "--no-owner",
            "--no-acl",
            "--file=$containerPath"
        )
        Invoke-Compose -Arguments @("exec", "-T", "db", "pg_restore", "--list", $containerPath) -Quiet
        Invoke-Compose -Arguments @("cp", "db:$containerPath", $partialPath)

        $backupFile = Get-Item -LiteralPath $partialPath
        if ($backupFile.Length -le 0) {
            throw "pg_dump produced an empty backup file"
        }

        [System.IO.File]::Move($partialPath, $backupPath)
        $sizeMiB = [Math]::Round((Get-Item -LiteralPath $backupPath).Length / 1MB, 2)
        Write-Output "Backup succeeded: $backupPath ($sizeMiB MiB)"
    }
    finally {
        Pop-Location
    }
}
catch {
    Write-Error "Backup failed: $($_.Exception.Message)"
    exit 1
}
finally {
    if (Test-Path -LiteralPath $partialPath) {
        Remove-Item -LiteralPath $partialPath -Force
    }

    try {
        Push-Location $projectRoot
        try {
            Invoke-Compose -Arguments @("exec", "-T", "db", "rm", "-f", "--", $containerPath)
        }
        finally {
            Pop-Location
        }
    }
    catch {
        Write-Warning "Could not remove the temporary dump from the database container; backup outcome is unchanged."
    }
}
