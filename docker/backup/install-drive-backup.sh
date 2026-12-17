#!/usr/bin/env bash
# Set up the nightly Google Drive backup (26 Oct 2026). Run on the server as the app's user,
# from the app folder, no sudo:
#
#   docker/backup/install-drive-backup.sh
#
# It needs the "gdrive" rclone remote — the Google Drive sign-in Gate Pass already uses. If
# this account doesn't have it yet, it prints the one sudo command that copies it over.
set -euo pipefail
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
REMOTE="gdrive"
FOLDER="$(sed -n 's/^DRIVE_BACKUP_TARGET=//p' "$APP_DIR/.env" 2>/dev/null | tail -1 | tr -d "\"'")"
FOLDER="${FOLDER:-$REMOTE:fz-service-backups}"

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

say "The Google Drive sign-in"
if ! rclone lsd "$REMOTE:" >/dev/null 2>&1; then
    cat <<HELP
    This account has no working '$REMOTE' remote yet. Gate Pass already signs in to the
    same Drive (bot@example.com); copy its sign-in to this account with:

      sudo install -D -o $(id -un) -g $(id -gn) -m 600 /opt/gate-pass/.config/rclone/rclone.conf ~/.config/rclone/rclone.conf

    then run this script again.
HELP
    exit 1
fi
echo "    '$REMOTE' works"
rclone mkdir "$FOLDER"
echo "    folder: $FOLDER"

say "The nightly timer (02:30 India time)"
mkdir -p ~/.config/systemd/user
cp "$APP_DIR/docker/backup/fz-drive-backup.service" "$APP_DIR/docker/backup/fz-drive-backup.timer" ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now fz-drive-backup.timer
systemctl --user list-timers fz-drive-backup.timer --no-pager | head -2

say "A first backup now, to prove it"
systemctl --user start fz-drive-backup.service \
    || { journalctl --user -u fz-drive-backup -n 20 --no-pager; exit 1; }
journalctl --user -u fz-drive-backup -n 6 --no-pager -o cat
echo
rclone lsl "$FOLDER"
cat <<DONE

    Done. Every night at 02:30 the newest backup goes to $FOLDER
    and is read back and checked. Nothing on Drive is ever erased.
    To see the last runs:

      journalctl --user -u fz-drive-backup -n 20 --no-pager -o cat
DONE
