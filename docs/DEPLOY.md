# Deploying and operating Ticketbridge

For an Ubuntu 24.04 server with Docker Engine and the Compose plugin. Commands run in the checkout
(`cd ticketbridge`) unless stated otherwise.

## What runs

| Service | Purpose | Notes |
|---|---|---|
| `nginx` | TLS, HTTP→HTTPS redirect, security headers, JSON access log | only service with host ports (80, 443) |
| `migrate` | one-shot: applies database migrations, then exits | runs before `app` on every `up` |
| `app` | Flask + gunicorn | non-root, read-only filesystem, no capabilities |
| `db` | PostgreSQL 16, data in the `pgdata` volume | internal network only |
| `backup` | nightly `pg_dump` into `./backups`, checked by restoring it | internal network only |

## 1. First install

```bash
git clone https://github.com/moeid404/ticketbridge.git && cd ticketbridge

./scripts/init-secrets.sh                              # secrets/ and backups/ (uses sudo)
./scripts/gen-selfsigned-cert.sh <server-ip-or-name>   # test server only, see "TLS" below
cp .env.example .env                                   # adjust ports etc. if needed

docker compose up -d --build
docker compose ps                                      # every service "healthy"
docker compose run --rm migrate flask --app "app:create_app()" create-admin
```

Firewall: allow SSH and ports 80/443 only (`sudo ufw allow OpenSSH && sudo ufw allow 80,443/tcp && sudo ufw enable`).
Docker publishes ports itself and bypasses ufw for them, which is fine here because nginx is the only
service that publishes any.

Checks: `curl -k https://localhost/readyz` answers `{"status":"ok"}` and
`docker compose logs backup` shows `backup complete` (the first backup runs at start).

## 2. Daily operation

```bash
docker compose ps                         # health of every service
docker compose logs -f app                # follow one service
docker compose logs --no-log-prefix app | jq 'select(.status >= 500)'   # server errors
docker compose logs --no-log-prefix nginx | jq 'select(.status == 401 or .status == 403)'
```

Every line from `app`, `nginx` and `backup` is one JSON object. Access logs carry a `request_id`
(the same value in the nginx line and the app line for one request) and never include query strings.
Docker keeps 5 files of 10 MB per service, then rotates.

## 3. Upgrade and rollback

```bash
docker compose run --rm backup once       # a fresh backup first
git fetch && git checkout <tag-or-commit>  # or: git pull on main
docker compose up -d --build              # migrations run automatically before the app starts
docker compose ps && curl -k https://localhost/readyz
```

**Rollback.** If the new version misbehaves: `git checkout <previous>` and `docker compose up -d --build`.
That is enough when the upgrade had no database migration. If it did (`migrations/versions/` changed),
the old code may not work with the new schema: restore the backup taken before the upgrade
(section 4) after checking out the previous version.

## 4. Backups and restore

* **What:** `backup` dumps the database every day at 02:00 UTC (`BACKUP_HOUR` in `.env`), writes
  `backups/ticketbridge-<UTC time>.dump`, then restores that dump into a scratch database and checks
  that the schema version and tables match. A dump that cannot be restored is reported as an error
  (`level":"ERROR"` in `docker compose logs backup`) and the service becomes `unhealthy`.
* **Retention:** the newest 14 dumps (`BACKUP_KEEP`). Pruning is by count, so if backups ever stop,
  the old ones stay.
* **Off the server:** the dumps hold every ticket and password hash and live on the same machine as the
  database. Copy `backups/` somewhere else too, for example from another machine:
  `rsync -a --include='ticketbridge-*.dump' --exclude='*' admin@server:/path/to/ticketbridge/backups/ /safe/place/`
  (the directory is readable by root and uid 999 only; use `sudo rsync` on the server or a root-capable account).
* **Take one now:** `docker compose run --rm backup once`

### Restore

```bash
ls backups/                                           # pick a dump
docker compose stop app nginx                         # nothing may be connected during a restore
docker compose exec backup /scripts/backup.sh restore /backups/ticketbridge-20261124T020000Z.dump
docker compose up -d                                  # starts app and nginx again
```

This **replaces the whole database** with the dump: anything written after the dump is lost.

### Prove it works

```bash
./scripts/test-backup-restore.sh
```

Creates a test user, backs up, deletes the user, restores, and checks the user is back. CI runs it on
every pull request. It briefly stops the app, so run it outside working hours on a live server.
Do the same once by hand on a copy of production data before you ever need it.

## 5. TLS

The test server uses a **self-signed certificate** (browsers warn). HSTS is **off** (`HSTS_MAX_AGE=0`)
because with a self-signed certificate HSTS would stop browsers from letting you click through the warning.

When a real hostname and certificate exist (see open question 1 in `docs/PLAN.md`):

```bash
./scripts/install-cert.sh /path/to/fullchain.pem /path/to/privkey.pem
```

The script checks that the certificate is valid for at least a week and matches the key, keeps the old
files in `certs/previous/`, and reloads nginx without downtime (it puts the old certificate back if nginx
rejects the new one). Then open the site in a browser, and once it is trusted, set `HSTS_MAX_AGE=31536000`
in `.env` and run `docker compose up -d`. Do not add `includeSubDomains` or `preload` unless every
subdomain is HTTPS-only for good.

Renewal is the same command with the new files. With Let's Encrypt, run `certbot` with a DNS challenge
(nginx owns port 80) and call `install-cert.sh` from certbot's `--deploy-hook`. A certificate that is
about to expire is the most common outage of a setup like this: calendar the expiry date.

The Content-Security-Policy is set by the app (it needs no nonces because there are no inline scripts or
styles); nginx adds `X-Content-Type-Options`, `X-Frame-Options` and `Referrer-Policy`.

## 6. Secrets

`secrets/secret_key` signs sessions: replacing it signs everyone out, nothing more.
`secrets/db_password` is set when the database is first created: **do not change the file alone**,
change it in PostgreSQL first (`ALTER USER`), then in the file, then `docker compose up -d`.
Both files are created by `init-secrets.sh`, never overwritten by it, and never committed.

## 7. Updates and scans

Dependabot opens weekly pull requests for Python packages, base images and GitHub Actions. Trivy scans
the app, nginx and postgres images (workflow *Image scan*) when the image inputs change, on `main`, and
every Monday; a red run means a fixable HIGH/CRITICAL vulnerability: merge the Dependabot update.

## Troubleshooting

| Symptom | Look at |
|---|---|
| Site unreachable | `docker compose ps`; `docker compose logs nginx` (certificate files missing or unreadable?) |
| 502 from nginx | `docker compose logs app`; is `app` healthy? |
| `app` restarts at boot | `docker compose logs migrate app` (a failed migration stops the app from starting) |
| `backup` unhealthy | `docker compose logs backup`; is `backups/` owned by uid 999 (`./scripts/init-secrets.sh` fixes it)? |
| Browser says certificate expired | `openssl x509 -in certs/tls.crt -noout -enddate`, then `install-cert.sh` |
| Locked-out user | wait 5 minutes (lockout), or an admin resets the password under **Users** |
| Disk filling up | `docker system df`; `backups/` size; log rotation is already limited per service |
