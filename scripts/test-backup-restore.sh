#!/usr/bin/env bash
# End-to-end proof that a backup can bring the data back. Run it against a running stack (used by CI).
#
#   1. create a marker user through the app's own CLI
#   2. take a backup (dump + restore into a scratch database + row-count comparison)
#   3. simulate a disaster: delete the marker user from the live database
#   4. stop app and nginx, restore the dump, start them again
#   5. check the marker user is back and the site answers
#
# Do not run it on a server with real data you care about: it writes a test user and restarts the app.
set -euo pipefail

cd "$(dirname "$0")/.."
COMPOSE=${COMPOSE:-docker compose}
USER_NAME="restore-check-$(date +%s)"
CLI=(flask --app "app:create_app()" create-admin --username "$USER_NAME" --full-name "Restore Check")

psql_live() {
    $COMPOSE exec -T db sh -c "psql -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -t -A -c \"$1\""
}

echo "1/5 create marker user ${USER_NAME}"
$COMPOSE run --rm -T migrate "${CLI[@]}" --password "$(openssl rand -hex 16)" > /dev/null
[[ "$(psql_live "select count(*) from users where username='${USER_NAME}'")" == "1" ]]

echo "2/5 backup and verify"
$COMPOSE exec -T -e STRICT_COUNTS=1 backup /scripts/backup.sh once
dump=$($COMPOSE exec -T backup sh -c 'ls -1 /backups/ticketbridge-*.dump | sort | tail -n 1' | tr -d '\r')
echo "    newest dump: ${dump}"

echo "3/5 simulate a disaster (delete the marker user)"
psql_live "delete from users where username='${USER_NAME}'" > /dev/null
[[ "$(psql_live "select count(*) from users where username='${USER_NAME}'")" == "0" ]]

echo "4/5 restore ${dump##*/}"
$COMPOSE stop app nginx
$COMPOSE exec -T backup /scripts/backup.sh restore "$dump"
$COMPOSE up -d --wait --wait-timeout 120 app nginx

echo "5/5 check the data is back and the site answers"
[[ "$(psql_live "select count(*) from users where username='${USER_NAME}'")" == "1" ]]
curl -fsSk "https://localhost:${HTTPS_PORT:-443}/readyz" > /dev/null

# Leave no test user behind.
psql_live "delete from users where username='${USER_NAME}'" > /dev/null
echo "OK: backup and restore work"
