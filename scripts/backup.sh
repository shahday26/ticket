#!/usr/bin/env bash
# Database backups for Ticketbridge. Runs inside the `backup` service (postgres image, so pg_dump matches the server).
#
#   backup.sh loop             every day at BACKUP_HOUR (UTC): dump, verify by restoring, prune. The service's default.
#   backup.sh once             one dump + verify + prune now:  docker compose run --rm backup once
#   backup.sh verify [file]    restore a dump (default: the newest) into a scratch database and compare it with the live one
#   backup.sh restore <file>   replace the live database with a dump. Stop app and nginx first (see docs/DEPLOY.md)
#   backup.sh healthcheck      healthy if the last successful backup is less than 36 hours old
#
# Dumps are custom-format (pg_dump -Fc): compressed, and pg_restore can restore parts of them.
# They contain every ticket and password hash, so the directory is private (0750) and should be copied off the server.
set -euo pipefail
umask 077  # dumps are readable by their owner only

BACKUP_DIR=${BACKUP_DIR:-/backups}
BACKUP_HOUR=${BACKUP_HOUR:-2}      # hour of the day (UTC, 0-23)
BACKUP_KEEP=${BACKUP_KEEP:-14}     # number of dumps to keep (one per day = two weeks)
PGHOST=${PGHOST:-db}
PGUSER=${PGUSER:-ticketbridge}
PGDATABASE=${PGDATABASE:-ticketbridge}
SCRATCH_DB="${PGDATABASE}_restore_check"
STAMP_FILE="${BACKUP_DIR}/.last_success"
export PGHOST PGUSER
export PGOPTIONS="-c client_min_messages=warning"  # no "database does not exist, skipping" notices in the JSON logs

if [[ -r /run/secrets/db_password ]]; then
    PGPASSWORD=$(< /run/secrets/db_password)
    export PGPASSWORD
fi

log() {  # log LEVEL message  ->  one JSON line, like the rest of the stack
    local msg=${2//\\/\\\\}
    msg=${msg//\"/\\\"}
    # stderr, so functions can still return a value on stdout; `docker compose logs` shows both.
    printf '{"ts":"%s","level":"%s","logger":"backup","msg":"%s"}\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "$msg" >&2
}

# Log an error and fail the current function. Callers use `|| return 1`: inside `cmd || other`, bash ignores
# `set -e`, so every step is checked explicitly and one failed night never stops the loop.
fail() { log ERROR "$*"; return 1; }

latest() { ls -1 "${BACKUP_DIR}"/ticketbridge-*.dump 2> /dev/null | sort | tail -n 1; }

psql_db() { psql --no-psqlrc -v ON_ERROR_STOP=1 -X -q -t -A -d "$1" -c "$2"; }

# "table row_count" for every table in a database: used to compare a restore with the original.
table_counts() {
    local db=$1 t
    for t in $(psql_db "$db" "select tablename from pg_tables where schemaname='public' order by 1"); do
        echo "${t} $(psql_db "$db" "select count(*) from \"${t}\"")"
    done
}

do_backup() {
    mkdir -p "$BACKUP_DIR"
    local name
    name="ticketbridge-$(date -u +%Y%m%dT%H%M%SZ).dump"
    local tmp="${BACKUP_DIR}/.${name}.partial"
    log INFO "dumping ${PGDATABASE} to ${name}"
    # --no-owner/--no-acl: the dump restores under whatever user the target uses.
    if ! pg_dump --format=custom --no-owner --no-acl --dbname="$PGDATABASE" --file="$tmp"; then
        rm -f "$tmp"
        fail "pg_dump failed"
        return 1
    fi
    # A dump must be readable before it counts.
    if ! pg_restore --list "$tmp" > /dev/null; then
        rm -f "$tmp"
        fail "dump is not readable by pg_restore"
        return 1
    fi
    mv "$tmp" "${BACKUP_DIR}/${name}"
    log INFO "dump written ($(du -h "${BACKUP_DIR}/${name}" | cut -f1))"
    echo "$name"
}

do_verify() {
    local file=${1:-$(latest)}
    if [[ -z "$file" || ! -r "$file" ]]; then
        fail "no dump to verify"
        return 1
    fi
    log INFO "verifying ${file##*/} by restoring it into ${SCRATCH_DB}"
    psql_db postgres "drop database if exists ${SCRATCH_DB}" > /dev/null || return 1
    psql_db postgres "create database ${SCRATCH_DB}" > /dev/null || return 1

    local ok=1
    verify_restored "$file" || ok=0
    # The scratch database is always dropped, pass or fail.
    psql_db postgres "drop database if exists ${SCRATCH_DB}" > /dev/null || log WARNING "could not drop ${SCRATCH_DB}"
    (( ok )) || return 1
}

verify_restored() {
    local file=$1 live restored live_tables restored_tables
    pg_restore --no-owner --no-acl --exit-on-error --dbname="$SCRATCH_DB" "$file" || { fail "restore into scratch database failed"; return 1; }

    live=$(psql_db "$PGDATABASE" "select version_num from alembic_version") || return 1
    restored=$(psql_db "$SCRATCH_DB" "select version_num from alembic_version") || { fail "restored database has no alembic_version"; return 1; }
    [[ "$live" == "$restored" ]] || { fail "schema version differs: live ${live}, restored ${restored}"; return 1; }

    live_tables=$(psql_db "$PGDATABASE" "select tablename from pg_tables where schemaname='public' order by 1") || return 1
    restored_tables=$(psql_db "$SCRATCH_DB" "select tablename from pg_tables where schemaname='public' order by 1") || return 1
    [[ "$live_tables" == "$restored_tables" ]] || { fail "table list differs between live and restored database"; return 1; }

    if [[ "${STRICT_COUNTS:-0}" == "1" ]]; then
        # Only meaningful when nobody is writing (used by the CI test and by manual checks).
        diff <(table_counts "$PGDATABASE") <(table_counts "$SCRATCH_DB") > /dev/null || { fail "row counts differ"; return 1; }
    fi
    log INFO "restore verified: schema ${restored}, $(echo "$restored_tables" | wc -l) tables"
}

do_prune() {
    local old
    old=$(ls -1 "${BACKUP_DIR}"/ticketbridge-*.dump 2> /dev/null | sort | head -n "-${BACKUP_KEEP}" || true)
    [[ -z "$old" ]] && return 0
    # Pruning is by count, not age: if backups ever stop, the existing ones are not deleted.
    echo "$old" | while read -r f; do rm -f -- "$f"; log INFO "pruned ${f##*/}"; done
}

do_once() {
    local name
    name=$(do_backup) || return 1
    do_verify "${BACKUP_DIR}/${name}" || return 1
    do_prune
    touch "$STAMP_FILE"
    log INFO "backup complete: ${name}"
}

do_restore() {
    local file=${1:-}
    [[ -n "$file" && -r "$file" ]] || { fail "usage: backup.sh restore <dump file>"; return 1; }
    log WARNING "replacing database ${PGDATABASE} with ${file##*/}"
    # Drop and recreate, then load. Nothing else may be connected: stop app and nginx first.
    psql_db postgres "select pg_terminate_backend(pid) from pg_stat_activity where datname='${PGDATABASE}' and pid <> pg_backend_pid()" > /dev/null || return 1
    psql_db postgres "drop database if exists ${PGDATABASE}" > /dev/null || return 1
    psql_db postgres "create database ${PGDATABASE}" > /dev/null || return 1
    pg_restore --no-owner --no-acl --exit-on-error --dbname="$PGDATABASE" "$file" || { fail "restore failed"; return 1; }
    log INFO "restore finished; start the stack again"
}

seconds_until_next_run() {
    local now target
    now=$(date -u +%s)
    target=$(date -u -d "today ${BACKUP_HOUR}:00" +%s)
    (( target > now )) || target=$(date -u -d "tomorrow ${BACKUP_HOUR}:00" +%s)
    echo $(( target - now ))
}

do_loop() {
    local retry=0 wait
    log INFO "backup service started: daily at ${BACKUP_HOUR}:00 UTC, keeping ${BACKUP_KEEP} dumps"
    # No backup in the last 24 hours (first start, or the server was off at the scheduled time): take one now.
    if [[ -z "$(find "$STAMP_FILE" -mmin -1440 2> /dev/null)" ]]; then
        do_once || retry=1
    fi
    while true; do
        if (( retry )); then
            wait=3600  # a failed backup is retried after an hour, not tomorrow
            log WARNING "last backup failed; retrying in ${wait}s"
        else
            wait=$(seconds_until_next_run)
            log INFO "next backup in ${wait}s"
        fi
        sleep "$wait"
        if do_once; then retry=0; else retry=1; fi
    done
}

case "${1:-loop}" in
    loop) do_loop ;;
    once) do_once || exit 1 ;;
    verify) shift; do_verify "${1:-}" || exit 1 ;;
    restore) shift; do_restore "${1:-}" || exit 1 ;;
    healthcheck) [[ -n "$(find "$STAMP_FILE" -mmin -2160 2> /dev/null)" ]] ;;
    *) fail "unknown command: $1 (loop, once, verify, restore, healthcheck)" || exit 2 ;;
esac
