# Scripts

## Request Scenarios Metrics

Use this script to measure backend request counts per user action and cache/latency metrics.

Command:

```bash
PYTHONPATH=. ./.venv/bin/python scripts/measure_request_scenarios.py
```

What it does:
- boots an isolated in-memory test app
- seeds representative operations/debts data
- runs user-like scenarios:
  - open dashboard
  - operations search
  - create operation + refresh
  - debts search
  - section switch without frontend cache (baseline)
  - section switch with frontend TTL cache policy (operations/debts/categories)
- prints a table with:
  - request totals per endpoint (`METHOD /api/v1/...`)
  - cache hit ratio
  - summary latency p50/p95

How to read output:
- request totals show backend cost of a user action
- cache hit ratio should be high for repeated dashboard summary reads
- p95 highlights tail latency regressions

Related automated guard:
- `tests/api/test_request_budgets_api.py`

## Release Check (One Command)

Run:

```bash
./scripts/release_check.sh
```

Default mode runs non-e2e suite only (`-m "not e2e"`).  
Include e2e when environment supports it:

```bash
RUN_E2E=1 ./scripts/release_check.sh
```

The e2e release mode runs browser suites in domain groups and keeps sync-Playwright preference tests isolated. Prefer it over a single mixed `pytest -q` command for complete release validation.

Include runtime API checks:

```bash
TOKEN=... BASE_URL=http://localhost:8001 ./scripts/release_check.sh
```

Strict mode:

```bash
REQUIRE_HEALTH=1 TOKEN=... BASE_URL=http://localhost:8001 ./scripts/release_check.sh
```

## Weekly Health Check (Lightweight Ops)

For small installations (`~2-3` active users), run this once a week:

```bash
TOKEN=... BASE_URL=http://localhost:8001 ./scripts/health_check.sh
```

What it checks:
- `GET /health` returns `{"status":"ok"}`
- `GET /ready` returns `200` only when PostgreSQL is reachable and its Alembic revision matches the application head.

## Encrypted PostgreSQL backup

Backups are opt-in and require an `rclone` destination outside the VPS. The scripts never retain a permanent local archive:

```bash
BACKUP_REMOTE_DIR=remote:financialassistant/postgres \
BACKUP_ENCRYPTION_PASSWORD_FILE=/secure/financialassistant-backup.pass \
BACKUP_RETENTION_DAYS=3 BACKUP_REMOTE_MAX_MB=100 BACKUP_SPOOL_MAX_MB=75 BACKUP_SPOOL_MAX_AGE_DAYS=3 \
./scripts/backup_postgres.sh
```

Verify one uploaded archive by restoring it into a disposable database:

```bash
BACKUP_OBJECT=remote:financialassistant/postgres/financialassistant-YYYYMMDDTHHMMSSZ.dump.enc \
BACKUP_ENCRYPTION_PASSWORD_FILE=/secure/financialassistant-backup.pass \
./scripts/verify_postgres_restore.sh
```

Production settings (2026-12-30):
- remote: Yandex Disk via root-only `rclone` config
- schedule: `financialassistant-backup.timer`, daily at `04:15 Europe/Minsk`
- retention: latest 3 snapshot dates, at most 100 decimal MB in the dedicated remote folder, 75 MB in the encrypted retry queue
- recovery key copy outside the VPS: `~/.config/financialassistant/backup-encryption.pass`
- first restore drill: passed against a disposable PostgreSQL database with 23 public tables

Inspect the latest run without exposing secrets:

```bash
systemctl list-timers financialassistant-backup.timer
systemctl status financialassistant-backup.service
journalctl -u financialassistant-backup.service -n 50 --no-pager
```

Yandex recovery (24 October 2026): the REST remote returns HTTP 410. The replacement
uses the official HTTPS WebDAV endpoint with a dedicated **Files WebDAV** app
password, stored only in `/root/.config/financialassistant-webdav.conf` (0600).
The timer environment `/root/.config/financialassistant-backup.env` selects
`RCLONE_CONFIG=/root/.config/financialassistant-webdav.conf` and
`BACKUP_REMOTE_DIR=yandex_backup_webdav:ФинАсист/PostgreSQL`. Keep the original
REST configuration and a private copy of the timer environment for rollback.
The destination folder and 04:15 Minsk schedule are unchanged. On 30 December the retention window was reduced to three days.

The provider may return 500 or time out before its uploaded object becomes
visible. Each transfer now requires downloading the encrypted body and comparing
SHA-256 before removing the queued source. Verification makes at most three
attempts (15/45-second pauses, 360-second command deadlines). A late upload error
is accepted only if the downloaded content matches; otherwise the archive stays
queued and the run fails. `last-upload.json` records `verification=sha256_readback`
and the digest. Newest snapshots are sent first, and retrying older ones never
replaces the latest-snapshot evidence. This verifies file integrity, not database
restorability; restore drills remain a separate requirement.

Only exact timestamped archive names in the dedicated directory qualify for
rotation. Read-back of the newest archive is mandatory before cloud cleanup.
A listing with a newer archive, wrong size, or duplicate name blocks deletion.
The local cap applies to queued files after a run. Temporary working space
is separate. A single oversize snapshot fails without discarding the last copy.
Use the systemd retry timer in `deploy/systemd` to process pending uploads at
12:23 and 20:23 Minsk. It never starts pg_dump. To retry now with the configured
destination, use `systemctl start financialassistant-backup-retry.service`.

Verified restore evidence: `financialassistant-20261023T223235829323Z.dump.enc`
(24 October 01:32 Minsk), 3,092,464 bytes, SHA-256
`cc50a88b879a9d8b3b4a31ec6451a09e552d9c96aa70fe3e905b116dbeaa341e`.
Downloaded from Yandex, decrypted with the separately stored recovery key and
restored in a temporary local PostgreSQL 16 cluster with TCP disabled. All 42
tables restored; revision `20261023_0055`, users present, foreign keys validated.
The temporary cluster was stopped and removed. Production database was not a
restore target. Older objects can still be unavailable while Yandex restores its
service; a successful new copy does not establish the health of every old backup.

**Operational result, 24 October:** the manual round-trip/restore above succeeded,
but the subsequent scheduled-service test did **not** recover reliable delivery.
Creation succeeded; upload returned HTTP 500 and the new object remained 404 on
direct HEAD/GET after bounded retries. Eight encrypted archives stayed queued;
retention did not run. The 10 October archive was listed but its download failed.
WebDAV authentication and directory listing work; replacing the password again is
not currently indicated. The timer now selects WebDAV and keeps its normal daily
schedule, but is not to be reported healthy until a full service run succeeds.
No application containers were restarted. The private server
`last-restore.json` records the successful manual restore independently of the
failed `last-run.json`; it must not be treated as successful automatic delivery.

Run `./.venv/bin/python scripts/runtime_preflight.py` before enabling stricter production configuration checks. It prints only non-secret status and does not change `.env`.
- `GET /api/v1/dashboard/summary` is available for authenticated user
- `GET /api/v1/dashboard/summary/metrics` returns valid telemetry and basic thresholds

Optional thresholds via env:
- `MAX_P95_MS` (default `250`)
- `MIN_CACHE_HIT_RATIO` (default `0.0`)
- `MAX_SUMMARY_GET_TOTAL` (default `0`, disabled)

## Telegram Admin Bot

Polling worker for admin access notifications and inline `Approve` / `Reject` actions:

```bash
PYTHONPATH=. ./.venv/bin/python scripts/run_telegram_admin_bot.py
```

Required env:
- `TELEGRAM_BOT_TOKEN`
- `ADMIN_TELEGRAM_IDS`

Optional env:
- `TELEGRAM_BOT_POLL_TIMEOUT_SECONDS` (default `25`)
- `TELEGRAM_BOT_RETRY_DELAY_SECONDS` (default `2`)
- `TELEGRAM_PLAN_REMINDER_SCAN_INTERVAL_SECONDS` (default `60`, effective minimum `15`)

Notes:
- the same worker is started by the Compose `bot` service
- admins must open the bot and press `Start` once before Telegram allows outbound notifications
- the same worker also sends due/overdue plan reminders to users who enabled `plans.reminders_enabled`
- when Redis is unavailable, the worker now sends an admin-only advisory about `local fallback` mode with a built-in `12h` cooldown and health-check guidance
- for local Web/API checks, the worker is optional; use `docker compose up --build -d app db` and keep `bot` stopped when local `.env` does not contain a valid Telegram token
- Telegram `401/403` polling responses are treated as invalid token/configuration and park the worker instead of busy-retrying

## Moderate backup / bot incident notifications (2026-10-24)

`financialassistant-monitor.timer` samples once per minute on the host. Install
both units from `deploy/systemd/`, then `systemctl daemon-reload` and
`systemctl enable --now financialassistant-monitor.timer`. The collector uses
only local backup evidence and a narrowly formatted `docker inspect`; it makes
no extra Yandex requests, reads no container environment, and performs no restart.
It sends a small JSON sample through stdin to the existing app container. Docker
socket access is not granted to the app; mail/Telegram credentials stay there.

Policy (critical-only, revised 2026-10-24):
- Backup: warn after 72 continuous hours without usable offsite-copy evidence,
  or 36 continuous hours of stale-copy evidence (already older than 36 hours).
  A failed retry/retention job while a recent external copy exists is journal-only.
  Replacing an old low-threshold backup incident restarts this confirmation period.
- Bot: warn after ten minutes continuously unhealthy/missing, or a burst of at
  least three observed restarts/recreations in 30 minutes persisting for ten
  minutes. The initial lifetime restart count is a baseline, not an incident.
- One warning per ongoing incident. Recovery is journal-only after five minutes
  of stable healthy samples. No hourly/daily reminders or healthy-status reports.
- Eligible incidents are combined and share the security cap: one attempt/hour,
  two/day per destination, including failed attempts.
- Failed delivery retries at most three times per state/channel; successful
  channels are not retried. Quotas and incident/delivery states persist in
  `security-alerts.sqlite3`. Unknown in-flight results after a crash are logged
  and not replayed, to avoid duplicates (a notification can be lost in that case).
- Gaps over three minutes reset the continuity test; stale samples cannot trigger
  notifications. Transitions and delivery outcomes are in `security.jsonl`;
  sampler success/failure is in `journalctl -u financialassistant-monitor.service`.

This is local monitoring, not independent uptime monitoring: if the server,
Docker, app alert worker or outbound network is down, it cannot deliver an alert
at that moment. The timer retries sampling automatically; the current state is
re-evaluated after recovery. No synthetic Telegram/email smoke messages are sent
by installation. An ongoing Yandex problem produces one warning only after the critical
confirmation period and shared quota allow it. It does not change the 04:15 Minsk
backup schedule or make unavailable Yandex storage healthy.
