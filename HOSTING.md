# Deploying V8 on different hosting providers

The application can run on any host that supports Python 3.10+ (or the included
Docker image), but **the database and secret settings must be configured for
that host**. There is no single password or setting that makes data persistent
on every hosting provider automatically.

## Recommended production configuration

Set these environment variables in the hosting dashboard (do not commit secrets
into Git):

- `APP_ENV=production`
- `SECRET_KEY` = a unique, random secret of at least 32 random bytes, encoded as
  hex. Keep it stable across restarts and deploys.
- `DATABASE_URL` = the provider's PostgreSQL connection URL. PostgreSQL is the
  recommended production database.
- `PGSSLMODE=require` when the managed database requires TLS.
- `HTTPS=1` when the public site is served over HTTPS.
- `ALLOW_REGISTRATION=0` (the default). Super Admin creates company accounts.
- `TRUST_PROXY=1` only when the app is behind a trusted reverse proxy/load balancer, so IP-based login throttling uses the client IP.

Use the provider's Python build command `pip install -r requirements.txt` and
start command `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4`.
If the provider uses Docker, build from the included Dockerfile; it listens on
`PORT` when supplied and otherwise on port 8000.

## SQLite alternative

SQLite is suitable for local development or a single-instance host with a
persistent disk. Set `SQLITE_PATH` to a writable file path on that persistent
disk, for example `/var/data/business.db`. Attach/mount the disk using the
provider's instructions. Do not rely on the app's default project directory on
hosts where the filesystem is temporary or replaced on deploy. Do not run
multiple app instances against a SQLite file on local ephemeral storage.

## Create or reset the Super Admin

Run the following command in the host's shell/console, using the **same
environment variables and database** as the running web service:

```bash
python create_super_admin.py
```

- If the email is new, the script creates a Super Admin account.
- If the email already belongs to a Super Admin, it resets that account's
  password.
- If the email belongs to a company account, it refuses to change it.
- Password input is hidden and must be at least 20 characters, including lowercase, uppercase, a digit, and a symbol. The database
  stores a Werkzeug password hash, not the plaintext password.

After resetting, sign out existing sessions and sign in again. Keep the new
password in a password manager; do not paste it into source code, logs, or chat.

## Important hosting notes

- A redeploy must keep the same PostgreSQL database (or the same attached
  persistent SQLite disk) and the same `SECRET_KEY`.
- A fresh empty database will not contain the previous Super Admin account;
  run the setup command against the intended database.
- Back up the database before upgrades and test restoring backups.
- Put the app behind HTTPS. Set the host's health check to `/healthz`.
- The in-process login-attempt limiter resets when workers restart and is not a
  distributed rate limiter. Add a shared production rate limiter and MFA before
  exposing a high-value admin account publicly.

## Super Admin privacy boundary

The Super Admin organization list displays only the organization account ID,
organization name, owner email, status, and creation time. It does not display
the owner name, staff list, user count, or company business records. Super Admin
requests to tenant business-data routes are denied by the application guard.

## Purchase record correction

Purchase deletion is disabled in this release. The current schema does not keep
a complete stock-cost movement ledger that can safely reconstruct weighted
average cost after a historical purchase is removed. Do not delete purchase rows
manually from the database. A proper purchase-return/adjustment ledger is required
before enabling that operation.


## Production readiness caveat

This build is a hardening candidate, not a fully audited accounting release.
Currency calculations use Python Decimal and dedicated exact columns (SQLite
TEXT and PostgreSQL NUMERIC); legacy floating-point columns remain for
compatibility and are not the source of truth for financial calculations. This
release does not include TOTP/MFA. Back up the database, verify the additive
migration and balances on a copy of the real database, add MFA, and run the full
automated suite against both SQLite and PostgreSQL before launch.
