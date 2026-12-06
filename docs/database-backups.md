# Local PostgreSQL backups

This runbook backs up the Docker Compose PostgreSQL 17 service named `db`, database `retainai`, using the database role `retainai`. The script does not read or print `.env`; `pg_dump` connects from inside the database container. Backups contain customer and account data, so keep the `backups` directory private and never commit or upload its contents.

## Create a backup

From the project root, with Docker Desktop and the Compose stack running:

```powershell
.\scripts\backup-postgres.ps1
```

The script writes a PostgreSQL custom-format archive to `backups\retainai_<UTC timestamp>.dump`. It checks PostgreSQL readiness, creates the archive in the database container, validates its archive directory, copies it to a temporary local filename, then renames it to the final name. It refuses to overwrite an existing file, reports success and size, and returns a non-zero exit code on failure. `backups\` is excluded by `.gitignore`.

## Encrypt and copy backups off-device

The `.dump` archive and the temporary archive inside the database container are **not encrypted by the backup script**. Keep the workstation volume and Docker's data volume on an encrypted device (Windows Device Encryption or BitLocker, when available). Restrict access to the `backups` directory and keep the drive recovery key separately from the drive.

For a zero-cost off-device copy, use an already-owned encrypted removable drive or a second trusted device with encrypted storage. Do not upload customer backups to a public or unapproved service. Example for an encrypted removable drive already assigned `X:`:

```powershell
$source = (Resolve-Path .\backups).Path
$destinationRoot = 'X:\'
if (-not (Test-Path -LiteralPath $destinationRoot -PathType Container)) {
    throw "The selected off-device drive is not available."
}
$destination = Join-Path $destinationRoot 'RetainAI-backups'
New-Item -ItemType Directory -Path $destination -Force | Out-Null

robocopy $source $destination 'retainai_*.dump' /COPY:DAT /R:2 /W:5
$copyResult = $LASTEXITCODE
if ($copyResult -ge 8) { throw "Off-device backup copy failed with Robocopy exit code $copyResult." }

$latest = Get-ChildItem -LiteralPath $source -Filter 'retainai_*.dump' -File |
    Sort-Object LastWriteTimeUtc -Descending |
    Select-Object -First 1
if (-not $latest) { throw "No backup archive was found to verify." }
$copy = Join-Path $destination $latest.Name
if (-not (Test-Path -LiteralPath $copy) -or
    (Get-FileHash -LiteralPath $latest.FullName).Hash -ne (Get-FileHash -LiteralPath $copy).Hash) {
    throw "The newest off-device copy is missing or its hash does not match."
}
```

Robocopy codes below 8 are non-fatal; the hash comparison verifies the newest copy. This command does not mirror or delete destination files. Never add `/MIR`, `/PURGE`, or `/MOVE`. Eject and store the encrypted drive separately after verification. If using file-level encryption, the free 7-Zip GUI can create a 7z archive with AES-256 encryption and encrypted filenames; enter the passphrase interactively, never put it in a command, script, or beside the archive, and verify decryption before relying on it. File-level encryption after backup does not protect the temporary plaintext archive, so device encryption is still needed during backup creation.

## Restore to a separate verification database

**Never restore a drill into `retainai`.** The following procedure creates a new, uniquely named database and intentionally does not drop it or use `pg_restore --clean` / `--create`. Use a fresh archive path from the `backups` directory.

```powershell
$backup = (Resolve-Path .\backups\retainai_<UTC timestamp>.dump).Path
$restoreDb = "retainai_restore_test_$([DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ'))"
$containerDump = "/tmp/$(Split-Path -Leaf $backup)"

docker compose exec -T db createdb -U retainai $restoreDb
if ($LASTEXITCODE -ne 0) { throw "Could not create the separate restore-test database." }

docker compose cp $backup "db:$containerDump"
if ($LASTEXITCODE -ne 0) { throw "Could not copy the archive into the database container." }

docker compose exec -T db pg_restore -U retainai "--dbname=$restoreDb" --exit-on-error --no-owner --no-acl $containerDump
if ($LASTEXITCODE -ne 0) { throw "Restore failed. Keep the test database for inspection; do not restore into retainai." }
```

Confirm the restored database has the expected Alembic revision, public table count, and representative data counts:

```powershell
$check = "SELECT (SELECT version_num FROM alembic_version) || '|' || (SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE') || '|' || (SELECT count(*) FROM organizations) || '|' || (SELECT count(*) FROM customers) || '|' || (SELECT count(*) FROM transactions);"

$sourceCounts = docker compose exec -T db psql -U retainai -d retainai -Atc $check
if ($LASTEXITCODE -ne 0) { throw "Could not query the source database." }
$restoredCounts = docker compose exec -T db psql -U retainai -d $restoreDb -Atc $check
if ($LASTEXITCODE -ne 0) { throw "Could not query the restored database." }

"Source revision|tables|organizations|customers|transactions: $sourceCounts"
"Restored revision|tables|organizations|customers|transactions: $restoredCounts"
if ($sourceCounts.Trim() -ne $restoredCounts.Trim()) {
    throw "Restore verification did not match the source counts. Keep both databases and investigate."
}
"Restore verification passed for $restoreDb. The test database was left in place."
```

The count comparison assumes no writes occur to the source during the backup and verification window. Run a drill during a quiet period. The verification database and temporary container archive are intentionally retained; inspect and remove either only through a separately approved maintenance step after confirming they are not needed. The source backup archive is never modified.

## Schedule daily backups on Windows

Use Task Scheduler under the same Windows account that runs Docker Desktop. Docker Desktop must be running when the task executes; a task running while that user's Docker engine is unavailable will fail safely and report a non-zero exit:

1. Choose **Create Task** and name it `RetainAI PostgreSQL backup`.
2. Set a daily trigger. Enable **Run task as soon as possible after a scheduled start is missed**.
3. Configure it for the Windows account that owns the Docker Desktop session. If Docker Desktop is not available to background tasks on this machine, select **Run only when user is logged on**. Do not save database passwords in the task.
4. Add an action to start `powershell.exe` with arguments `-NoProfile -NonInteractive -File "C:\path\to\churn master\scripts\backup-postgres.ps1"`. Set **Start in** to the project root.
5. In **Settings**, prevent parallel instances and configure a retry after failure. Confirm Docker Desktop is running at the scheduled time.
6. Run the task once manually from Task Scheduler. Confirm the last result is `0`, review its history, and verify a new timestamped archive exists. If redirecting output to a log, put the log in an access-controlled directory and do not log environment values.

The script reports failures through a non-zero process exit code. Task Scheduler does not automatically email alerts; inspect task history regularly. A local backup on the same machine is not protection against disk loss; verify the separate off-device copy and periodically run a restore drill from that copy.

## Review backup retention

Choose a retention window that meets your recovery needs, then run a read-only inventory:

```powershell
.\scripts\report-backup-retention.ps1 -RetentionDays 30
```

The report shows archive count, total size, newest/oldest archive times, and how many exceed the review window. It never deletes or overwrites backups. Pruning remains a manual maintenance action requiring an approved retention policy and confirmation that a verified restore point will remain.

## Limitations

- Retention is report-only; automatic deletion is intentionally disabled to protect existing recovery data.
- The backup is not encrypted by this script. Use device encryption during creation and protect the directory with Windows file permissions.
- This is a local logical backup, not point-in-time recovery or an off-site disaster-recovery plan.
- A restore drill proves archive readability and selected schema/data counts, not every application workflow. Test login and representative tenant-scoped reads on the restored database separately when required.
