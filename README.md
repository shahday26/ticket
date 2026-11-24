# Ticketbridge

Single entry point for requests from **Sales** to the IT teams (**Sysops**, **SOC**, **NOC**).
See [docs/PLAN.md](docs/PLAN.md) for the scope, data model and the phased build plan.

**Status:** Phases 0–6 done (foundation, Docker Compose, database schema, sign-in and user management, requests and tickets, frontend polish, backups/logging/TLS tooling). Waiting on a hostname for the real certificate.
Sales submit requests; each one is split into a ticket per team (Sysops / SOC / NOC) that the team works from its queue.

## Run it (Ubuntu 24.04 + Docker)

```bash
git clone https://github.com/moeid404/ticketbridge.git && cd ticketbridge

./scripts/init-secrets.sh                      # random SECRET_KEY and DB password -> ./secrets/ (uses sudo)
./scripts/gen-selfsigned-cert.sh <server-ip-or-name>   # self-signed TLS cert -> ./certs/
cp .env.example .env                           # then edit if you need other ports

docker compose up -d --build
docker compose ps                              # every service should be "healthy"
curl -k https://localhost/healthz              # {"status":"ok"}
curl -k https://localhost/readyz               # {"status":"ok"}  (checks the database too)
```

Create the first admin (it asks for the password; 12+ characters):

```bash
docker compose run --rm migrate flask --app "app:create_app()" create-admin
```

Then open `https://<server>/`, sign in, and add the other users under **Users**. Users created
by an admin must choose their own password at first sign-in.

Browsers will warn about the certificate: it is self-signed, which is fine on the test server.

| Service | What it does | Reachable from |
|---|---|---|
| `nginx` | TLS, HTTP→HTTPS redirect, security headers | host ports 80/443 |
| `migrate` | one-shot job: applies database migrations, then exits | `db` only |
| `app` | Flask + gunicorn, runs as a non-root user, read-only filesystem | `nginx` only |
| `db` | PostgreSQL 16, data in the `pgdata` volume | `app` and `backup` (internal network) |
| `backup` | nightly `pg_dump` into `./backups`, verified by a test restore | `db` only |

Operating it (upgrade, backups and restore, real certificate, troubleshooting): [docs/DEPLOY.md](docs/DEPLOY.md).

Useful commands: `docker compose logs -f app`, `docker compose down` (keeps data),
`docker compose down -v` (**deletes the database**).

## Develop

```bash
uv sync                      # installs into .venv (Python 3.12)
uv run ruff check . && uv run ruff format --check . && uv run mypy
uv run pytest                # tests marked `db` need PostgreSQL, see tests/conftest.py
```

Database changes: edit the models, then `uv run flask --app "app:create_app()" db migrate -m "what changed"`,
review the generated file in `migrations/versions/`, and commit it. CI fails if models and migrations differ.

Dependencies are pinned in `uv.lock`; change them with `uv add <pkg>` / `uv lock --upgrade-package <pkg>`.

## Workflow

One branch, `main`. Each change goes through a short-lived branch and a PR; CI must pass; the PR is merged and the branch deleted.
