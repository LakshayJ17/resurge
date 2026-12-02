#!/usr/bin/env bash
# Nightly backup of everything the app keeps: accounts, analyses, reports, the chat index. Run from cron on the
# server (docs/DEPLOY.md):
#   30 21 * * * $HOME/resurge/deploy/backup.sh >> $HOME/resurge/backup.log 2>&1
#
# - The databases are copied with SQLite's own backup, so a copy taken while the app is writing is still complete.
# - Keeps the newest 7 copies on the server, in ~/backups.
# - Also uploads each copy to Oracle Object Storage when ~/.config/resurge-backup-url holds an upload link (a
#   pre-authenticated request that can only add files: it cannot read, list or delete). The file is named after the
#   day of the month, so the bucket holds about one month of copies and never grows past 31 files.
# - After an upload, tells the app, so /healthz shows the backup's age and the uptime check warns if it gets old.
set -euo pipefail
umask 077   # the copies hold account data: readable by this server user only

CONTAINER="resurge-resurge-1"
DIR="$HOME/backups"
URL_FILE="$HOME/.config/resurge-backup-url"
KEEP=7
log() { echo "$(date -u '+%Y-%m-%d %H:%M:%S') $*"; }

exec 9>"/tmp/resurge-deploy.lock"
flock -w 900 9   # never while a deploy restarts the app (deploy/auto-deploy.sh holds the same lock)

mkdir -p "$DIR"
chmod 700 "$DIR"
file="$DIR/resurge-$(date -u +%Y-%m-%d).tar.gz"
tmp="$DIR/.partial.tar.gz"
trap 'rm -f "$tmp"' EXIT   # no half-written copy is ever left behind

# Inside the app's container (it can read every file, as the user that wrote them), stream a .tar.gz of /data.
docker exec -i "$CONTAINER" python - > "$tmp" <<'PY'
import os, sqlite3, sys, tarfile, tempfile

with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as tar:
    for root, dirs, files in os.walk("/data"):
        dirs.sort()
        for name in sorted(files):
            path = os.path.join(root, name)
            arcname = os.path.relpath(path, "/data")
            if name.endswith(("-wal", "-shm", "-journal")):
                continue  # part of a database's live state; the backup below already includes it
            if name.endswith((".db", ".sqlite")):
                with tempfile.NamedTemporaryFile(suffix=".db") as copy:
                    src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
                    dst = sqlite3.connect(copy.name)
                    src.backup(dst)
                    dst.close()
                    src.close()
                    tar.add(copy.name, arcname=arcname)
            else:
                tar.add(path, arcname=arcname, recursive=False)
PY

# check the copy before keeping it: it must unpack and hold the accounts database
tar -tzf "$tmp" | grep -x "data/accounts.db" >/dev/null
mv "$tmp" "$file"
ls -1t "$DIR"/resurge-*.tar.gz | tail -n +$((KEEP + 1)) | xargs -r rm --
size="$(du -h "$file" | cut -f1)"

if [ ! -s "$URL_FILE" ]; then
  log "saved $(basename "$file") ($size) on this server only: no upload link in $URL_FILE"
  exit 0
fi
name="resurge-day-$(date -u +%d).tar.gz"
curl -fsS --retry 3 --retry-delay 30 --max-time 600 -T "$file" "$(cat "$URL_FILE")$name" -o /dev/null
docker exec "$CONTAINER" touch /data/data/.last-backup
log "saved $(basename "$file") ($size), uploaded as $name"
