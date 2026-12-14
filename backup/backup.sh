#!/bin/sh
# Encrypted off-site backups of the Puszek database.
#
#   backup.sh schedule   back up every day at BACKUP_HOUR_UTC (default command)
#   backup.sh now        back up once and exit
#
# Each backup is a tar.gz of the SQLite database (a consistent copy made with the SQLite
# backup API) and the anti-raid structure backups, encrypted with age for AGE_RECIPIENTS
# and copied with rclone to BACKUP_REMOTE. Only public keys are on the server, so the
# server cannot decrypt its own backups.
set -eu
set -o pipefail

DATA_DIR=${DATA_DIR:-/data}
DB_FILE=${DB_FILE:-$DATA_DIR/puszek.db}
BACKUP_HOUR_UTC=${BACKUP_HOUR_UTC:-2}
BACKUP_KEEP_DAYS=${BACKUP_KEEP_DAYS:-30}
BACKUP_HEARTBEAT_URL=${BACKUP_HEARTBEAT_URL:-}

log() {
    echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $*"
}

check_settings() {
    : "${AGE_RECIPIENTS:?set AGE_RECIPIENTS to one or more age public keys (age1...)}"
    : "${BACKUP_REMOTE:?set BACKUP_REMOTE to an rclone destination, e.g. offsite:puszek}"
    case $BACKUP_HOUR_UTC in
        [0-9] | 1[0-9] | 2[0-3]) ;;
        *) log "BACKUP_HOUR_UTC must be 0-23" >&2; exit 2 ;;
    esac
}

backup_once() {
    check_settings
    if [ ! -f "$DB_FILE" ]; then
        log "Database $DB_FILE not found" >&2
        exit 1
    fi
    stamp=$(date -u +%Y%m%dT%H%M%SZ)
    name="puszek-$stamp.tar.gz.age"
    work=$(mktemp -d)
    trap 'rm -rf "$work"' EXIT
    mkdir "$work/puszek"

    sqlite3 "$DB_FILE" ".backup '$work/puszek/puszek.db'"
    result=$(sqlite3 "$work/puszek/puszek.db" "PRAGMA integrity_check;")
    if [ "$result" != "ok" ]; then
        log "Integrity check of the copy failed" >&2
        exit 1
    fi
    if [ -d "$DATA_DIR/backups" ]; then
        cp -R "$DATA_DIR/backups" "$work/puszek/structure"
    fi

    printf '%s\n' $AGE_RECIPIENTS >"$work/recipients"
    tar -C "$work" -czf - puszek | age -R "$work/recipients" -o "$work/$name"
    rclone copyto "$work/$name" "$BACKUP_REMOTE/$name"
    log "Uploaded $name ($(wc -c <"$work/$name") bytes)"

    if [ "$BACKUP_KEEP_DAYS" -gt 0 ]; then
        rclone delete "$BACKUP_REMOTE" --min-age "${BACKUP_KEEP_DAYS}d" \
            --include 'puszek-*.tar.gz.age'
    fi
    if [ -n "$BACKUP_HEARTBEAT_URL" ]; then
        wget -q -T 10 -O /dev/null "$BACKUP_HEARTBEAT_URL" || log "Heartbeat ping failed" >&2
    fi
}

seconds_until_next_run() {
    now=$(date -u +%s)
    next=$((now - now % 86400 + BACKUP_HOUR_UTC * 3600))
    if [ "$next" -le "$now" ]; then
        next=$((next + 86400))
    fi
    echo $((next - now))
}

case ${1:-schedule} in
    now)
        backup_once
        ;;
    schedule)
        check_settings
        log "Daily backups at $BACKUP_HOUR_UTC:00 UTC to $BACKUP_REMOTE"
        while true; do
            sleep "$(seconds_until_next_run)"
            # A child process, so that set -e stops a failed backup half-way.
            "$0" now || log "Backup failed" >&2
        done
        ;;
    *)
        echo "usage: $0 [schedule|now]" >&2
        exit 2
        ;;
esac
