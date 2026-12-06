# Backup and restore

Stop the application first: `uv run health-research backup` takes exclusive ownership of the data directory and reconciles pending publication operations. Backups are placed in `DATA_DIR/backups/<backup_id>/`, or under the root supplied by `--dest`. The command prints JSON with `backup`, `verified`, and `problems` and exits 1 if verification fails. The manifest records hashes, schema versions, workspace generations, and publication receipt counts. Referenced vault blobs and workspace analysis files are included; orphan blobs, secrets, `.env`, and `.owner.lock` are excluded. Re-authorize providers after restoring because their credentials are not backed up.

Stop the application before restoring. Restore the chosen backup offline into a new, empty directory using `uv run health-research restore BACKUP_PATH TARGET_DATA_DIR`. Restore verifies the backup, imports the graph into an isolated instance, checks migrations, vault hashes and publication receipts, and runs representative queries. Review the report and resolve any problems before switching `DATA_DIR` to the restored directory and restarting the application. Keep the original data until the restored instance has been checked.

Keep multiple dated backups according to your recovery needs, and periodically test a restore. Store copies separately from the live data: deleting live data does not delete separately stored backups, but backups inside the live data directory will be deleted with that directory. Encryption at rest is the host's responsibility; use an encrypted volume for both live data and backups.

## Online backup (Kubernetes CronJob)

Set `BACKUP_TOKEN` on the application from a Kubernetes Secret and optionally set `BACKUP_KEEP` (default 14, range 1–365). The endpoint creates and verifies a backup in `DATA_DIR/backups`, then removes the oldest completed backup directories beyond that limit. A failed verification returns HTTP 500 and does not prune backups. Backup files remain on the application's volume, so copy them to separate protected storage and periodically test a restore.

Example: create a Secret named `backup-credentials` with a strong random value under `token`, configure that same Secret as `BACKUP_TOKEN` on the application, and apply this CronJob in the application's namespace. Adjust the service name, port, schedule, and image to your deployment:

```yaml
apiVersion: batch/v1
kind: CronJob
metadata:
  name: personal-medical-agent-backup
spec:
  schedule: "0 2 * * *"
  concurrencyPolicy: Forbid
  jobTemplate:
    spec:
      template:
        spec:
          restartPolicy: OnFailure
          containers:
            - name: backup
              image: curlimages/curl:8.12.1
              env:
                - name: BACKUP_TOKEN
                  valueFrom:
                    secretKeyRef:
                      name: backup-credentials
                      key: token
              command: ["/bin/sh", "-c"]
              args:
                - 'curl --fail --silent --show-error -X POST -H "Authorization: Bearer $BACKUP_TOKEN" http://personal-medical-agent.default.svc:8765/api/v1/admin/backup'
```

The Service call is unencrypted; restrict network access to trusted cluster workloads and protect the Secret. The endpoint accepts this bearer token without proxy identity, so keep the token private. To restore, stop the application and use the offline restore procedure above with a selected backup and a new empty target directory.
