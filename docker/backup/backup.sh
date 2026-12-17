#!/bin/sh
# Nightly pg_dump at BACKUP_HOUR (local time). Keeps BACKUP_KEEP_DAILY daily dumps;
# the dump taken on the 1st of each month is also copied to monthly/ and kept for
# BACKUP_KEEP_MONTHLY months. Restore instructions are in README.md.
set -eu

BACKUP_HOUR="${BACKUP_HOUR:-2}"
KEEP_DAILY="${BACKUP_KEEP_DAILY:-30}"
KEEP_MONTHLY="${BACKUP_KEEP_MONTHLY:-12}"
mkdir -p /backups/daily /backups/monthly

run_backup() {
    stamp=$(date +%Y-%m-%d_%H%M)
    file="/backups/daily/fzservice_${stamp}.dump"
    echo "$(date) backing up to ${file}"
    pg_dump -h db -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f "${file}.part"
    mv "${file}.part" "${file}"
    if [ "$(date +%d)" = "01" ]; then
        cp "${file}" /backups/monthly/
    fi
    find /backups/daily -name '*.dump' -mtime +"${KEEP_DAILY}" -delete
    find /backups/monthly -name '*.dump' -mtime +$((KEEP_MONTHLY * 31)) -delete
    echo "$(date) backup done"
}

if [ "${1:-}" = "now" ]; then
    run_backup
    exit 0
fi

while true; do
    now=$(date +%s)
    next=$(date -d "today ${BACKUP_HOUR}:00" +%s)
    [ "$next" -le "$now" ] && next=$(date -d "tomorrow ${BACKUP_HOUR}:00" +%s)
    sleep $((next - now))
    run_backup || echo "$(date) BACKUP FAILED"
done
