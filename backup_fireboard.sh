#!/bin/sh
# ============================================================
#  Fire Board Estimator - database backup (Linux / WSL)
#
#  1. Dumps the whole PostgreSQL database to BACKUP_DIR/daily
#     on the WSL's own disk (works even when C: is not readable)
#  2. The first backup of each month is also kept in "monthly"
#  3. Copies the new backup to WIN_DIR (C:\fireboard_backup).
#     If C: cannot be read or written, it tries to re-mount C: once;
#     if that fails, a [WARNING] is written - the backup itself is still OK
#  - Results are written to BACKUP_DIR/backup.log, and the same lines are
#    added to WIN_DIR/backup.log when C: works
#  - Exit code: 0 = OK, 1 = backup failed, 2 = backup OK but no copy on C:
#  - Run as root from cron, e.g. every hour:
#      5 * * * * /opt/fireboard/backup_fireboard.sh
# ============================================================

# ---------- Settings ----------
APP_DIR=/opt/fireboard
BACKUP_DIR=/var/backups/fireboard       # main backups, on the WSL disk
WIN_DIR=/mnt/c/fireboard_backup         # = C:\fireboard_backup on Windows; "" = no copy
WIN_MOUNT=/mnt/c                        # where C: is mounted in WSL
WIN_DRIVE='C:\'                         # the Windows drive for WIN_MOUNT
WIN_UID=1000                            # owner of /mnt/c files (same as the WSL default mount)
DAILY_KEEP=14                           # days
MONTHLY_KEEP=400                        # days
COPY_TO=""                              # optional third copy, e.g. /mnt/nas/fireboard
TIMEOUT=30                              # seconds; a broken C: mount can hang instead of failing

# ---------- Prepare ----------
umask 077                               # backups contain prices: only root can read them
DAILY="$BACKUP_DIR/daily"
MONTHLY="$BACKUP_DIR/monthly"
LOG="$BACKUP_DIR/backup.log"
mkdir -p "$DAILY" "$MONTHLY" || { echo "Cannot create $BACKUP_DIR"; exit 1; }
STAMP=$(date +%Y-%m-%d_%H%M)
MONTH=$(date +%Y-%m)
NAME="fireboard-$STAMP.dump"
FILE="$DAILY/$NAME"
TMP="$FILE.tmp"
RUNLOG=$(mktemp) || exit 1              # this run's lines, added to the C: log at the end
WIN_READY=0

log()  { line="$(date '+%Y-%m-%d %H:%M:%S') $*"; echo "$line" >> "$LOG"; echo "$line" >> "$RUNLOG"; }
fail() { rm -f "$TMP"; log "[FAILED] $*"; log "Backup FAILED - see the messages above."
         copy_log; rm -f "$RUNLOG"; exit 1; }

# ---------- C: helpers ----------
# win_ok: the C: folder can be created, written and read back (with a time limit)
win_ok() {
    timeout "$TIMEOUT" mkdir -p "$WIN_DIR/daily" "$WIN_DIR/monthly" 2>/dev/null || return 1
    timeout "$TIMEOUT" sh -c 'echo ok > "$1" && [ "$(cat "$1")" = ok ] && rm -f "$1"' \
        sh "$WIN_DIR/.write_test" 2>/dev/null
}

# remount: un-mount the broken C: and mount it again (needs root)
remount() {
    [ "$(id -u)" = "0" ] || { log "[WARNING] Not root - cannot re-mount $WIN_MOUNT"; return 1; }
    umount -l "$WIN_MOUNT" 2>/dev/null
    timeout "$TIMEOUT" mount -t drvfs "$WIN_DRIVE" "$WIN_MOUNT" -o "uid=$WIN_UID,gid=$WIN_UID" 2>>"$LOG"
}

# check_win: sets WIN_READY=1 when C: works (re-mounting once if needed)
check_win() {
    [ -n "$WIN_DIR" ] || return 1
    if win_ok; then WIN_READY=1; return 0; fi
    log "[WARNING] Cannot read/write $WIN_DIR - trying to re-mount $WIN_MOUNT"
    if remount && win_ok; then
        log "Re-mounted $WIN_MOUNT - $WIN_DIR works again"
        WIN_READY=1; return 0
    fi
    log "[WARNING] $WIN_DIR still not working. Fix: in PowerShell run  wsl --shutdown  (stops the website 1-2 minutes)"
    return 1
}

# copy_log: add this run's lines to the log on C: (only if C: works)
copy_log() {
    [ "$WIN_READY" = 1 ] || return 0
    timeout "$TIMEOUT" sh -c 'cat "$1" >> "$2"' sh "$RUNLOG" "$WIN_DIR/backup.log" 2>/dev/null
}

# win_copy SRC DEST: copy via a .tmp name and check the size, so a half copy is never left behind
win_copy() {
    if timeout "$TIMEOUT" cp --preserve=timestamps "$1" "$2.tmp" 2>/dev/null \
        && [ "$(stat -c %s "$1")" = "$(timeout "$TIMEOUT" stat -c %s "$2.tmp" 2>/dev/null)" ] \
        && timeout "$TIMEOUT" mv -f "$2.tmp" "$2" 2>/dev/null; then
        return 0
    fi
    timeout "$TIMEOUT" rm -f "$2.tmp" 2>/dev/null
    return 1
}

log "---------- Backup started $STAMP ----------"
check_win                               # early, so that a failure below is also logged on C:
cd "$APP_DIR" || fail "Folder not found: $APP_DIR"

# ---------- 1. Docker and database must be running ----------
docker info >/dev/null 2>&1 || fail "Docker is not running. Run: systemctl start docker"
[ -n "$(docker compose ps -q --status running db)" ] || fail "Database container is not running. Run: docker compose up -d"

# ---------- 2. Dump (to the WSL disk) ----------
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$TMP" \
    || fail "pg_dump failed."

# ---------- 3. Check the file ----------
docker compose exec -T db pg_restore --list < "$TMP" >/dev/null 2>&1 \
    || fail "Backup file is damaged - pg_restore cannot read it."
SIZE=$(stat -c %s "$TMP")
[ "$SIZE" -gt 1000 ] || fail "Backup file too small - $SIZE bytes"
mv "$TMP" "$FILE" || fail "Could not save $FILE"
log "[OK] $FILE - $SIZE bytes"

# ---------- 4. Monthly copy ----------
if [ ! -f "$MONTHLY/fireboard-$MONTH.dump" ]; then
    if cp "$FILE" "$MONTHLY/fireboard-$MONTH.dump"; then
        log "Monthly copy saved: fireboard-$MONTH.dump"
    else
        log "[WARNING] Could not save the monthly copy"
    fi
fi

# ---------- 5. Copy to C: ----------
RESULT=0
if [ -n "$WIN_DIR" ]; then
    if [ "$WIN_READY" = 1 ] && win_copy "$FILE" "$WIN_DIR/daily/$NAME"; then
        log "Copied to $WIN_DIR/daily"
        # also copy older backups that C: does not have yet (made while C: was broken)
        for SUB in daily monthly; do
            for M in "$BACKUP_DIR/$SUB"/fireboard-*.dump; do
                [ -f "$M" ] || continue
                [ -f "$WIN_DIR/$SUB/${M##*/}" ] && continue
                if win_copy "$M" "$WIN_DIR/$SUB/${M##*/}"; then
                    log "Missing copy on C: added: $SUB/${M##*/}"
                else
                    log "[WARNING] Could not copy ${M##*/} to $WIN_DIR/$SUB"
                fi
            done
        done
        timeout "$TIMEOUT" find "$WIN_DIR/daily" -name 'fireboard-*.dump' -mtime +"$DAILY_KEEP" -delete 2>/dev/null
        timeout "$TIMEOUT" find "$WIN_DIR/monthly" -name 'fireboard-*.dump' -mtime +"$MONTHLY_KEEP" -delete 2>/dev/null
    else
        log "[WARNING] No copy on C: this time - the backup itself is OK ($FILE)"
        RESULT=2
    fi
fi

# ---------- 6. Optional third copy ----------
if [ -n "$COPY_TO" ]; then
    if timeout "$TIMEOUT" cp "$FILE" "$COPY_TO/" 2>/dev/null; then
        log "Copied to $COPY_TO"
    else
        log "[WARNING] Could not copy to $COPY_TO - the backup itself is OK"
    fi
fi

# ---------- 7. Remove old backups (WSL disk) ----------
find "$DAILY" -name 'fireboard-*.dump' -mtime +"$DAILY_KEEP" -delete
find "$MONTHLY" -name 'fireboard-*.dump' -mtime +"$MONTHLY_KEEP" -delete

log "Done."
copy_log
rm -f "$RUNLOG"
exit "$RESULT"
