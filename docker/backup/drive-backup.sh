#!/usr/bin/env bash
# Daily copy of the database backup to Google Drive (26 Oct 2026), the same way Gate Pass's
# register goes there: rclone, the "gdrive" remote (bot@example.com), but in its own
# folder, fz-service-backups.
#
#   docker/backup/drive-backup.sh            # run by the fz-drive-backup timer, 02:30 IST
#
# 1. Takes the newest nightly dump (the backup container makes it at 02:00); none from today
#    yet → takes one now.
# 2. Uploads it and reads the upload back, checking it byte for byte.
#
# It never erases anything on Drive (27 Oct 2026): every night's backup stays there until the
# user says which to delete.
#
# The server's own disk keeps its 30 daily / 12 monthly dumps as before. Settings (.env):
#   DRIVE_BACKUP_TARGET   rclone path, default gdrive:fz-service-backups
#   BACKUP_DIR            where the nightly dumps are (default ./backups)
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$APP_DIR"

# One value from .env, without sourcing it (its secrets stay out of this shell).
env_value() { [ -f .env ] && sed -n "s/^$1=//p" .env | tail -1 | tr -d "\"'" || true; }

TARGET="${DRIVE_BACKUP_TARGET:-$(env_value DRIVE_BACKUP_TARGET)}"
TARGET="${TARGET:-gdrive:fz-service-backups}"
BACKUP_DIR="${BACKUP_DIR:-$(env_value BACKUP_DIR)}"
BACKUP_DIR="${BACKUP_DIR:-$APP_DIR/backups}"
TAKE_BACKUP="${TAKE_BACKUP:-docker compose exec -T backup /backup.sh now}"

say() { printf '%s  %s\n' "$(date '+%F %T')" "$*"; }
die() { say "ERROR: $*"; exit 1; }

command -v rclone >/dev/null || die "rclone is not installed"
rclone lsd "${TARGET%%:*}:" >/dev/null 2>&1 \
    || die "the rclone remote '${TARGET%%:*}' does not answer — run docker/backup/install-drive-backup.sh"

# ---- 1. today's dump ----------------------------------------------------------------------
today="$(TZ=Asia/Kolkata date +%F)"
newest() { ls -1 "$BACKUP_DIR"/daily/fzservice_*.dump 2>/dev/null | sort | tail -1; }
dump="$(newest)"
if [ -z "$dump" ] || [ "$(basename "$dump" | cut -c11-20)" != "$today" ]; then
    say "no dump from today yet — taking one"
    $TAKE_BACKUP >/dev/null || die "could not take a backup"
    dump="$(newest)"
fi
name="$(basename "$dump")"

# ---- 2. upload and prove it -----------------------------------------------------------------
rclone copyto "$dump" "$TARGET/$name" --no-traverse
local_sum="$(sha256sum <"$dump" | awk '{print $1}')"
remote_sum="$(rclone cat "$TARGET/$name" 2>/dev/null | sha256sum | awk '{print $1}' || true)"
[ "$local_sum" = "$remote_sum" ] || die "$name on Drive does not match the server's copy"
say "ok  $name on Drive ($(du -h "$dump" | cut -f1)), read back and matches"
