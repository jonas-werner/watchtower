# Installation and recovery

## Device access

The first pairing code grants administrator access. Under **System status → Device access**, choose a role and generate a single-use code. The default is Viewer. Each new code replaces any unused invitation and expires in 15 minutes. Sessions last 60 days. Sign out on a device to end its session.

| Capability | Viewer | Administrator |
| --- | --- | --- |
| Live video, archive, detections, playback and downloads | Yes | Yes |
| Star or unstar media and review delivery events | No | Yes |
| Manage cameras, settings and cloud services | No | Yes |
| Issue invitations and view system status | No | Yes |

If all administrators lose access or a device is lost, run the following command from the project directory on the server. It asks for confirmation, signs out every device and issues one new administrator code. Use an account with access to the state database. Existing WebRTC media sessions can outlive the signaling connection. Restart the stream service if immediate termination of existing streams is necessary.

```sh
python3 scripts/recover_admin.py
```

## Storage and backup

The web service has read-only archive access. It checks for directory changes every 30 seconds after each scan, revisits recent uploads and reconciles the complete archive hourly. Updates to an old file in place may appear only after a full reconciliation.

The optional maintenance profile runs hourly. It removes eligible FTP JPEGs and delivery evidence after 90 days, and maintains daily metadata snapshots in `.runtime/state/backups` with a 14-day retention window. It has write access to the incoming folder. Check those paths before enabling it.

```sh
docker compose --profile maintenance up -d --build
```

Snapshots include a SQLite database, a camera inventory when available and a protected-media manifest. Active sessions and pending invitations are removed from the snapshot database. The manifest lists files and digests. Back up the corresponding `protected/` media separately, along with any archive, event images and timelapses you want to retain.

Keep an independent, protected copy of `.runtime/credentials.key` separate from the database. Store the original server configuration, including `.env`, `.runtime/config.json`, `.runtime/go2rtc.yaml` and optional service environment files, in restricted backup storage. Imported stream URLs and service environment files can contain unencrypted credentials. The key protects the database values only. Anyone with both key and database can decrypt them.

### Rehearse restoration

1. Work on an isolated host with the same application version. Keep all services stopped. Restore the original configuration, the key and the protected media to a fresh location. Restrict directory access to the service owner and set key permissions to 0600.
2. Install the Python dependencies from the README. From the project root, verify an offline snapshot against the restored state root. Replace the example date and paths with your backup locations. The key defaults to `.runtime/credentials.key`. Set `WATCHTOWER_KEY_FILE` to use a different location.

```sh
.venv/bin/python scripts/check_restore.py /backup/2025-01-02 .runtime/state
```

3. Only after verification, copy the snapshot's `watchtower.db` to an otherwise database-free state directory. Keep the restored media in place. Never mix a restored database with old SQLite WAL or SHM files. Preserve the previous installation offline.
4. Run `python3 scripts/recover_admin.py` to create an administrator code. Start only the web and stream services. Pair the browser, verify configuration and play a protected recording. Check worker settings, upload destinations and retention rules before enabling any additional service.

### Upgrade from an unencrypted installation

Stop all services and make an offline backup before upgrading. For a compatible existing Watchtower state directory, run `python3 scripts/prepare_upgrade.py` on the server before starting the new images. It creates missing runtime files and refuses to generate a replacement key for encrypted settings. Copy the key to separate secure storage. On startup Watchtower encrypts the camera registry and Rekognition settings. Existing paired sessions retain administrator access. Use the recovery command to reset them if appropriate.

Review old plaintext backups and SQLite files separately. Migration does not erase previous copies. Existing custom deployment overrides, external volumes and legacy recorder configurations require individual review. Never run this beside a second writer using the same archive or queue.

## Optional recording services

The web and stream services run without these profiles. Start with a disposable archive. Set `LEGACY_ROOT` in `.env` to the archive root, distinct from the incoming directory. Configure one writer per queue and one retention process per archive.

### Ingest an existing upload queue

Find the **Archive ID** in System settings for each registered camera. Set `CAMERA_NAMES` in `.env` to a comma-separated list of upload-folder and Archive ID pairs. For example, `CAMERA_NAMES=cam_one:cam_0123456789ab` maps uploads under `.runtime/incoming/cam_one/events/` to the corresponding camera. Use simple letters, digits, underscores and hyphens. Replace the example ID.

```sh
docker compose --profile ingest up -d --build ingest
```

The worker waits at least 45 seconds for a stable size and modification time. It copies to a temporary file on the archive disk and publishes the completed file with a hard link before removing the source. Use a filesystem supporting hard links and directory synchronization. Budget space for both files. A failed copy leaves the upload available for retry. A crash between publication and source removal can leave a duplicate. Inspect stale partial files with ingest stopped.

### Receive camera uploads by FTP

Use FTP only on an isolated camera network. FTP transfers credentials and footage without transport encryption. Prefer an existing protected upload mechanism if available. Configure each camera to upload MP4 files to its own `events/` directory. Supply unique credentials in `.runtime/ftp.env` using the format `CAMERA_FTP_CREDENTIALS=cam_one:<password>`. Use lowercase usernames starting with `cam_` and passwords without spaces, commas, quotes or colons. Match each username to its upload folder in `CAMERA_NAMES`.

```sh
docker compose --profile ftp --profile ingest up -d --build ftp ingest
```

The receiver binds TCP 21 and passive TCP ports 21100–21110 on the configured interface. Verify a test clip from each camera before depending on this service.

### Retention

```sh
docker compose --profile retention up -d --build retention
docker compose --profile retention logs retention
```

The default is a dry run. Inspect the proposed actions and back up important recordings first. The default policy targets 10% free space, keeps the most recent seven days of recordings and uses 90 days for archive timelapses and delivery images. Configure `RETENTION_MIN_FREE_PERCENT`, `RETENTION_MIN_DAYS` and `RETENTION_ARCHIVE_DAYS` in `.env`. Verify the archive mount. Setting `RETENTION_DRY_RUN=false` and recreating the retention container enables permanent deletion.

When stopping optional services, include the same profiles you used to start them. For the entire project, use `docker compose --profile "*" stop`.
