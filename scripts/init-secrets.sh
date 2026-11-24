#!/usr/bin/env bash
# Generate the Docker secrets Ticketbridge needs, if they don't exist yet.
#
# Existing secrets are never overwritten: changing db_password after the
# database was created would lock the app out of it.
#
# Compose (without Swarm) mounts secret files with their host owner and mode,
# so ownership is set to the users inside the containers:
#   secret_key   owner 10001 (app)                  mode 0400
#   db_password  owner 10001 (app), group 999 (postgres)  mode 0440
# It also creates ./backups for the backup service. All of this needs root, so the script uses sudo when not run as root.
set -euo pipefail

APP_UID=10001
PG_GID=999

cd "$(dirname "$0")/.."
umask 077
mkdir -p secrets

SUDO=""
if [[ $EUID -ne 0 ]]; then
    SUDO="sudo"
fi

make_secret() {
    local name=$1 bytes=$2
    local path="secrets/${name}"
    if $SUDO test -s "$path"; then
        echo "keep    ${path} (already exists)"
    else
        openssl rand -hex "$bytes" | tr -d '\n' | $SUDO tee "$path" > /dev/null
        echo "created ${path}"
    fi
}

make_secret secret_key 32
make_secret db_password 24

$SUDO chown "${APP_UID}:${APP_UID}" secrets/secret_key
$SUDO chmod 0400 secrets/secret_key
$SUDO chown "${APP_UID}:${PG_GID}" secrets/db_password
$SUDO chmod 0440 secrets/db_password

# Backup directory for the `backup` service (runs as the postgres user, uid/gid 999). Dumps hold every
# ticket and password hash, so only that user and root can read them.
$SUDO mkdir -p backups
$SUDO chown "${PG_GID}:${PG_GID}" backups
$SUDO chmod 0750 backups
echo "ready   backups/ (owner ${PG_GID}, mode 0750)"
