#!/usr/bin/env bash
# Deploys the newest tested version by itself. Run every 5 minutes from cron on the server (docs/DEPLOY.md):
#   */5 * * * * $HOME/resurge/deploy/auto-deploy.sh >> $HOME/resurge/deploy.log 2>&1
#
# - Only versions that passed the tests are deployed: GitHub builds an image (tagged sha-<commit>) only after the
#   tests pass, so the newest commit that has an image is the one to run. Commits without one (still building, tests
#   failed, documentation only) are skipped.
# - Never interrupts an analysis: waits until none is running or queued (a restart would pause it until it resumes).
# - Rolls back if the new version is not healthy within 3 minutes.
# - Pulls from GitHub; nothing on GitHub can log in to this server. Silent when there is nothing to do.
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="ghcr.io/lakshayj17/resurge"
STATE="$APP_DIR/.deployed"   # the commit now running
cd "$APP_DIR"

exec 9>"/tmp/resurge-deploy.lock"
flock -n 9 || exit 0   # a deploy is already under way

log() { echo "$(date -u '+%Y-%m-%d %H:%M:%S') $*"; }
compose() { RESURGE_IMAGE="$1" docker compose --profile caddy "${@:2}"; }

git fetch -q origin main

# the newest of the last 20 commits whose tested image exists
target=""
for commit in $(git rev-list -n 20 origin/main); do
  if docker manifest inspect "$IMAGE:sha-${commit:0:7}" >/dev/null 2>&1; then
    target="$commit"
    break
  fi
done
[ -n "$target" ] || exit 0
current="$(cat "$STATE" 2>/dev/null || true)"
[ "$target" != "$current" ] || exit 0

# never during an analysis
busy="$(docker exec resurge-resurge-1 python -c "import sqlite3; print(sqlite3.connect('file:/data/data/accounts.db?mode=ro', uri=True).execute(\"SELECT COUNT(*) FROM jobs WHERE status IN ('running', 'queued')\").fetchone()[0])" 2>/dev/null || echo 0)"
if [ "$busy" != "0" ]; then
  exit 0   # try again in 5 minutes
fi

log "deploying ${target:0:7} (was ${current:0:7})"
old_head="$(git rev-parse HEAD)"
old_image="$(docker inspect -f '{{.Image}}' resurge-resurge-1 2>/dev/null || true)"
[ -z "$old_image" ] || docker tag "$old_image" "$IMAGE:rollback"

git merge -q --ff-only "$target"
compose "$IMAGE:sha-${target:0:7}" pull -q resurge
compose "$IMAGE:sha-${target:0:7}" up -d
if ! git diff --quiet "$old_head" "$target" -- deploy/Caddyfile; then
  docker compose exec -T caddy caddy reload --config /etc/caddy/Caddyfile >/dev/null 2>&1 || log "caddy reload failed"
fi

for _ in $(seq 1 36); do   # up to 3 minutes
  status="$(docker inspect -f '{{.State.Health.Status}}' resurge-resurge-1 2>/dev/null || echo missing)"
  if [ "$status" = "healthy" ]; then
    echo "$target" > "$STATE"
    docker image prune -af --filter "until=168h" >/dev/null 2>&1 || true   # images unused for a week
    log "deployed ${target:0:7}: healthy"
    exit 0
  fi
  sleep 5
done

log "${target:0:7} is not healthy ($status): rolling back"
git reset -q --hard "$old_head"
if [ -n "$old_image" ]; then
  compose "$IMAGE:rollback" up -d
fi
echo "$target" > "$STATE"   # do not retry this version; the next good commit replaces it
log "rolled back to ${old_head:0:7}"
exit 1
