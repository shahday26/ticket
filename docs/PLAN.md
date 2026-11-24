# Ticketbridge: Build Plan

Ticketbridge is the single entry point for requests from **Sales** to the IT teams (**Sysops**, **SOC**, **NOC**).
Sales submits a request for a client (new VMs, or changes to existing VMs); Ticketbridge routes each part
to the team that owns it, and the team tracks it to completion.

This is a rewrite of a prototype (`app.py`, Flask + SQLite). We keep the idea and the flow, and leave its
shortcuts behind. See [Lessons from the prototype](#lessons-from-the-prototype).

We work in phases. Each phase ends in a PR that can be reviewed, merged and deployed on its own.

---

## Scope

### In scope (v1)
- Sign-in with roles: `sales`, `sysops`, `soc`, `noc`, `admin`.
- Sales creates a request for a **new** or **existing** client:
  - **New VMs**: name, OS, vCPU, RAM, disks, optional custom partitions → **Sysops**.
  - **Modify existing VMs**: resources → **Sysops**, ACL → **SOC**, bandwidth → **NOC**.
- One request is split into **one ticket per owning team**; the tickets stay linked to their request.
- Teams move tickets through a defined lifecycle, add comments, and assign a ticket to a team member.
- Sales sees their requests and the state of every ticket under them, and can cancel before work starts.
- Admin manages users from the UI.
- Full audit trail of who changed what and when.
- Runs with **Docker Compose** on an Ubuntu 24.04 VM.

### Out of scope for now
- Email / Slack notifications (planned later, see Phase 7).
- SSO / LDAP / Active Directory sign-in.
- Automatic provisioning (creating the VM from the ticket).

---

## Tech stack

| Layer | Choice | Why |
|---|---|---|
| Language | Python 3.12 | Same as the prototype, team already reads it |
| Web framework | Flask 3 with the **app factory** pattern and **blueprints** | Small, known, testable |
| ORM / migrations | SQLAlchemy 2 + **Alembic** (via Flask-Migrate) | Versioned schema changes, no `CREATE TABLE IF NOT EXISTS` on every request |
| Database | **PostgreSQL 16** | Concurrent users, real types (`timestamptz`, enums), backups with `pg_dump` |
| Validation | Pydantic v2 | One explicit schema per input, clear error messages |
| Auth | Flask-Login, Argon2 password hashes | Standard session handling |
| CSRF | Flask-WTF `CSRFProtect` | Every state-changing request carries a token |
| Rate limiting | Flask-Limiter | Throttle sign-in attempts |
| Templates | Server-rendered Jinja2 + a small static JS file | No inline scripts, allows a strict CSP |
| App server | Gunicorn | Production WSGI server |
| Reverse proxy | Nginx | TLS, security headers, static files |
| Tests | pytest + a real Postgres in CI | Tests run against the same database as production |
| Lint / format | Ruff (lint + format), mypy | One tool, fast, enforced in CI |
| CI | GitHub Actions | Lint, type check, tests, Docker build on every PR |

---

## Architecture

```
            ┌────────────┐      ┌──────────────┐      ┌──────────────┐
 browser ──▶│   nginx    │─────▶│  app         │─────▶│  db          │
   HTTPS    │ TLS, hdrs, │ HTTP │  gunicorn +  │  SQL │  postgres:16 │
            │ static     │      │  Flask       │      │  volume      │
            └────────────┘      └──────────────┘      └──────────────┘
                 :443              internal only          internal only
```

- Only nginx publishes a port on the host. `app` and `db` are on an internal Compose network.
- Configuration comes from environment variables (`.env`, never committed). `.env.example` documents them.
- The app **refuses to start** if a required secret (e.g. `SECRET_KEY`, `DATABASE_URL`) is missing.

### Repository layout (target)

```
ticketbridge/
├── app/
│   ├── __init__.py          # create_app() factory
│   ├── config.py            # settings from env, validated at startup
│   ├── extensions.py        # db, migrate, login, csrf, limiter
│   ├── models/              # SQLAlchemy models
│   ├── schemas/             # Pydantic input schemas
│   ├── services/            # business logic (routing, lifecycle)
│   ├── auth/                # blueprint: sign in/out
│   ├── requests/            # blueprint: create/list/view requests
│   ├── tickets/             # blueprint: team queue, status, comments
│   ├── admin/               # blueprint: user management
│   ├── templates/
│   └── static/
├── migrations/              # Alembic
├── tests/
├── docker/
│   ├── nginx/nginx.conf
│   └── app/entrypoint.sh
├── Dockerfile
├── compose.yaml
├── compose.override.yaml    # local dev only
├── .env.example
├── pyproject.toml           # dependencies + tool config
├── requirements.lock        # pinned, hashed dependencies
└── docs/
```

---

## Data model (draft)

```
users           id, username (unique), full_name, role, team, password_hash,
                is_active, created_at, last_login_at

requests        id, client_name, client_type (new|existing), kind (new_vms|modify),
                notes, created_by → users, created_at, cancelled_at

tickets         id, request_id → requests, team (sysops|soc|noc),
                status, assignee_id → users (nullable), created_at, updated_at

vm_specs        id, ticket_id → tickets, name, os, vcpu, ram_gb, notes
disks           id, vm_spec_id → vm_specs, position, size_gb, partitioning (default|custom)
partitions      id, disk_id → disks, mount_point, size_gb, filesystem

changes         id, ticket_id → tickets, type (resources|acl|bandwidth), target_vm, details (jsonb)

ticket_events   id, ticket_id → tickets, actor_id → users, at,
                event (created|status_changed|assigned|commented|cancelled),
                from_status, to_status, comment
```

Notes:
- Timestamps are `timestamptz`, stored in UTC and shown in the user's local time.
- Statuses, roles and teams are database enums (or check constraints), not free text.
- VM specs are proper rows, not a JSON blob, so they can be searched and validated.
  ACL/bandwidth details stay `jsonb` because their fields differ per change type; each type has its own Pydantic schema.
- History lives in `ticket_events` (one row per event), not a JSON array inside the ticket row.
- Numbers are positive integers with sensible upper bounds (e.g. vCPU 1–128, RAM 1–2048 GB).
- Sum of custom partitions cannot exceed the disk size.

### Ticket lifecycle

```
          ┌──────────── cancel (sales, only while open) ───────────┐
          │                                                         ▼
 open ──▶ in_progress ──▶ done                                  cancelled
   │          │
   └──────────┴──▶ rejected (comment required)
```

- Allowed transitions are enforced in one place (`services/lifecycle.py`).
- `done`, `rejected` and `cancelled` are final. Re-opening is an explicit, logged action for team leads/admin only.
- Moving to `rejected` requires a comment so Sales knows why.

### Permissions

| Action | sales | sysops / soc / noc | admin |
|---|---|---|---|
| Create request | ✅ | ❌ | ✅ |
| See own requests | ✅ | n/a | ✅ |
| See team queue | ❌ | own team only | all |
| Change ticket status / assign / comment | ❌ (comment only on own) | own team only | ✅ |
| Cancel request | own, while all tickets are `open` | ❌ | ✅ |
| Manage users | ❌ | ❌ | ✅ |

Every check happens on the server. The UI only hides what the server would refuse anyway.

---

## Lessons from the prototype

These are the things the prototype did that we **do not** repeat.

| Prototype | Problem | Ticketbridge |
|---|---|---|
| `SECRET_KEY` falls back to `"change-me-before-production"` | Anyone who reads the code can forge a session and sign in as admin | No default. App fails to start without it |
| Whole app (Python, HTML, CSS, JS) in one 330-line file | Hard to review, test or change safely | App factory, blueprints, templates and static files |
| SQLite file, `chmod 666`, shipped inside the zip with password hashes | Data and hashes leak with the code; any local user can write the DB | Postgres in its own container and volume; DB never in git |
| `venv` shipped with the code, no `requirements.txt` | Not reproducible, not portable | `pyproject.toml` + pinned lock file, installed in the Docker image |
| `CREATE TABLE IF NOT EXISTS` on every connection | No way to evolve the schema | Alembic migrations, run once on deploy |
| History stored as a JSON array in a text column | Can't query, easy to corrupt | `ticket_events` table |
| Request details stored as a JSON blob | No validation in the DB, can't search | Normalized tables, `jsonb` only where shape varies |
| Any status → any status (e.g. `done` → `open`) | No real workflow | Explicit state machine |
| Split tickets not linked | Sales can't see "my request" as one thing | `tickets.request_id` |
| No CSRF protection | Relies only on `SameSite=Lax` | CSRF token on every form/POST |
| No sign-in rate limit | Password guessing | Flask-Limiter on `/login` |
| Session cookie without `Secure` | Cookie sent over plain HTTP | `Secure`, `HttpOnly`, `SameSite=Lax`, HTTPS only |
| `python app.py` runs the dev server on `0.0.0.0` | Debug server exposed | Gunicorn only, behind nginx; dev server only in local compose |
| Field names taken from UI label text (`"VM name"`) | Renaming a label breaks stored data | Stable keys in schemas; labels only in templates |
| Server local time, no timezone | Wrong times across servers | UTC in DB, `timestamptz` |
| Users only via CLI, no way to disable | No offboarding | Admin UI; users are deactivated, not deleted |
| `alert()`, inline `onclick`, inline `<script>` | Blocks a strict Content-Security-Policy | Static JS file, event listeners, strict CSP |
| `num()` accepted negatives / floats for CPU | Invalid specs reach the team | Pydantic schemas with bounds |
| No tests, no CI | Regressions go unnoticed | pytest + CI required to merge |

---

## Phases

Each phase is one PR (sometimes two). A phase is done when its checklist is ticked and CI is green.

### Phase 0: Repository foundation ✅
- [x] `README.md`, `.gitignore`, `.editorconfig`, `.dockerignore`
- [x] `pyproject.toml` + `uv.lock` (pinned), Ruff, mypy (strict) and pytest config
- [x] Pre-commit hooks (Ruff, whitespace, private-key detection)
- [x] GitHub Actions: lint + type check + tests on PostgreSQL + Docker build and smoke test
- [ ] Branch protection on `main` (PR + green CI required). *Mo sets this in GitHub settings.*

### Phase 1: Docker Compose skeleton ✅
- [x] Multi-stage `Dockerfile`: slim base, pinned versions, **non-root user**, no build tools in the final image
- [x] `compose.yaml` with `nginx`, `app`, `db`; the `db` network is `internal`; only nginx publishes ports
- [x] Postgres with a named volume and a `healthcheck`; `app` waits on `db` being healthy
- [x] Secrets as Docker secret files (`secrets/`), generated by `scripts/init-secrets.sh`, never in `.env` or git
- [x] App validates config on startup and fails fast (no default secrets)
- [x] Minimal Flask factory with `/healthz` (liveness) and `/readyz` (database check)
- [x] **Self-signed TLS** on nginx for the test server (`scripts/gen-selfsigned-cert.sh`), HTTP redirects to HTTPS
- [x] `compose.dev.yaml` for local development (dev server with reload, DB port on localhost)
- [x] CI builds the image and smoke-tests the whole stack

**Result:** `docker compose up -d` on the VM shows a healthy stack.

### Phase 2: Database and models ✅
- [x] SQLAlchemy 2 typed models for the data model above (`app/models/`), with CHECK constraints for ranges and enums
- [x] Alembic (Flask-Migrate) with an initial migration; constraint naming convention so migrations stay deterministic
- [x] Migrations run as a one-shot `migrate` service in Compose; `app` starts only after it succeeds
- [x] Tests on PostgreSQL: round trips, constraints, cascade/restrict rules, "models match migrations", downgrade/upgrade
- Not enforced by the database (done in the service layer, Phase 4): custom partitions must not exceed the disk size; ticket status transitions.
- Differences from the draft above: `users.team` was dropped (a user's team is their role); enums are `VARCHAR` + `CHECK`, not native PostgreSQL enums, so adding a value is a simple migration.

### Phase 3: Authentication and users ✅
- [x] Sign in / sign out with Flask-Login; Argon2id password hashes (re-hashed automatically if the parameters change)
- [x] **Secure by default:** every route requires sign-in unless it is explicitly public; admin pages are admin-only
- [x] CSRF token on every POST (Flask-WTF), `Secure`/`HttpOnly`/`SameSite=Lax` cookie, session timeout (8 h), new session at sign-in
- [x] Brute-force protection: per-IP rate limit on `/login` and per-account lockout (5 failures → 5 min); one generic error message, so responses never reveal whether a user exists, is locked or is deactivated
- [x] Password policy per NIST 800-63B (12–128 characters, no composition rules); changing a password signs out every other session
- [x] Safe `next=` redirects (no open redirect), `Cache-Control: no-store`, strict Content-Security-Policy (no inline scripts or styles)
- [x] `flask create-admin` CLI for the first admin
- [x] Admin UI: create user, change name/role, deactivate/reactivate, reset password (temporary, must be changed at next sign-in); an admin cannot lock themselves out and the last active admin cannot be removed
- [x] Tests for every role/route pair, lockout, session handling and the admin rules
- Known limit: the per-IP rate limit counts per gunicorn worker (in-memory). The per-account lockout is shared (database). A shared store (Redis) can be added if needed.

### Phase 4: Requests and tickets ✅
- [x] Sales form: client, client type, new VMs or modifications. Dynamic parts (add VM / disk / partition / change) are a static JS file that posts JSON; no inline scripts
- [x] Pydantic validation with readable per-field errors (VM names, vCPU/RAM/disk bounds, partitions must fit the disk and use each mount point once, one schema per change type, unknown fields rejected)
- [x] Routing service: one ticket per owning team, linked to the request, created in one transaction
- [x] Ticket state machine in one place (`services/lifecycle.py`): open → in progress → done, reject needs a comment, only an admin re-opens (with a reason)
- [x] Visibility in one place (`services/access.py`): Sales see their own requests, a team sees its own tickets, admin sees all; anything else is a 404
- [x] Team queue: filter by status, "assigned to me", client search, team (admin), pagination; finished tickets hidden by default
- [x] Ticket page: details, status change, assignment to an active team member, comments, full history
- [x] Sales: "My requests" with every ticket's status, and cancel while no team has started
- [x] Tests: schemas, lifecycle, every role/route combination, filters/pagination, XSS escaping, plus a real-browser run against the Docker stack

### Phase 5: Frontend quality ✅
- [x] Shared layout: skip link, labelled main navigation with the current page marked (`aria-current`), one `h1` per page, tables that scroll inside their card instead of widening the page
- [x] Light/dark theme follows the system (`color-scheme` too, so form controls match); every colour pair checked for WCAG AA contrast in both themes (this fixed unreadable links and the "in progress" chip in dark mode)
- [x] Narrow screens (checked at 375 px): header and navigation wrap into rows, forms stack, 44 px touch targets on touch screens, no sideways page scroll on any page
- [x] Static JS only for the dynamic form parts. Blocks are numbered ("VM 2", "Disk 1"), buttons say what they act on ("Remove disk 1 of VM 2"), focus moves into a new block and to a neighbour after a removal, server errors take focus, the last block cannot be removed (announced)
- [x] Forms: every field has a label, errors are tied to their field (`aria-invalid`, `aria-describedby`), flash messages use `role="status"` / `role="alert"`, ids are unique on pages with several forms
- [x] Checks that stay: `tests/test_frontend.py` renders every kind of page and checks lang/viewport/title, one `h1`, no skipped heading levels, skip link, labels on all fields (including the JS `<template>` blocks), table captions and headers, CSP-safe markup, unique ids, current-page marker
- [x] Verified in a real browser with axe-core (WCAG 2.0/2.1 A and AA plus best practices) in light, dark and phone views: no violations. Keyboard run: skip link, add/remove blocks, error focus, successful submit

### Phase 6: Production hardening and operations ✅ (except the real certificate)
- [x] Structured JSON logs on stdout from app, gunicorn, nginx and backup; one `request_id` follows a request from nginx into the app; query strings are never logged
- [x] Daily `pg_dump` backup service (14 dumps kept, pruned by count), each dump verified by restoring it into a scratch database; the service turns `unhealthy` if backups stop. `scripts/test-backup-restore.sh` proves the whole cycle (data, disaster, restore) and runs in CI
- [x] TLS operations: `scripts/install-cert.sh` (validates, keeps the old files, reloads nginx, rolls back if nginx refuses). HSTS is configurable and **off** while the certificate is self-signed (it would make the browser warning impossible to click through); CSP stays in the app (no nonces needed)
- [x] `docs/DEPLOY.md`: first install, operation, upgrade and rollback, backup and restore, TLS, secrets, troubleshooting
- [x] Dependabot (uv, Docker, Compose, Actions) and a Trivy image scan (app, nginx, postgres) as a separate workflow
- [ ] **Blocked on a decision:** the real certificate. Needs a hostname and a certificate source (open question 1); the tooling is ready
- Known limits: backups live on the same server until someone copies `backups/` elsewhere (DEPLOY.md shows how); gunicorn's rate limit is still per worker

### Phase 7: Later
- [ ] Notifications (email and/or Slack)
- [ ] SSO / LDAP sign-in
- [ ] Reports: tickets per team, time to done
- [ ] Admin-managed catalogs (OS list, filesystems) instead of hard-coded lists

---

## Conventions

- One long-lived branch: `main`. Short-lived branch per change, PR into `main`, squash merge, branch deleted after merge.
- Commit messages: [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, `chore:` …).
- No secrets in git. `.env` is ignored; CI uses GitHub Actions secrets.
- Every PR: CI green, a short description of what changed and how it was tested.

---

## Open questions

1. **Domain and TLS (later):** the test server uses a self-signed certificate. What hostname and certificate source (internal CA, Let's Encrypt) will production use?
2. **Team leads:** do we need a "lead" role per team who can re-open tickets and see team stats, or is `admin` enough for v1?
3. **Multiple teams per user:** can one person belong to more than one team (e.g. Sysops and NOC)?
4. **OS list:** is the prototype's OS list correct and complete for what we offer clients?
5. **ACL / bandwidth fields:** are the prototype's fields what SOC and NOC actually need on a ticket?
