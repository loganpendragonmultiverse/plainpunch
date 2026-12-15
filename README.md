# PlainPunch

PlainPunch is a small self-hosted time clock without surveillance. Employees make explicit clock-in, clock-out, and break punches; they can review their own history and request corrections. Administrators review those requests, export CSV records, and retain an immutable audit trail of every material action.

It deliberately does **not** track location, screenshots, keystrokes, browser activity, applications, or productivity scores.

## What it includes

- Employee web sign-in, self-service password changes, and an optional shared kiosk
- Explicit shift and break punches
- Personal shift history with date filters, CSV export, and calculated worked time
- Administrator-reviewed corrections for existing punches and completed missing shifts, with an employee status view
- Before-and-after evidence for approved corrections
- In-app account management and administrator CSV export
- UTC storage with configurable local-time display
- SQLite, Docker Compose, health check, and documented backup path

## Three-minute setup with Docker

```bash
cp .env.example .env
# Replace PLAINPUNCH_SECRET_KEY and set your timezone in .env.
docker compose up -d --build
docker compose exec app plainpunch --database /data/plainpunch.sqlite3 create-admin \
  --name "Administrator" --email admin@example.org --employee-code ADMIN
```

Open `http://localhost:8080`. Put TLS and rate limiting in front of the service before exposing it outside a trusted network.

## Local development

```bash
python -m venv .venv
python -m pip install -e ".[dev]"
plainpunch init-db
plainpunch create-admin --name "Administrator" --email admin@example.org --employee-code ADMIN
flask --app plainpunch:create_app run --debug
```

## Missed clock-in

If a completed shift has no punch record, sign in and choose **Request a missing shift** above your recent history. Enter the actual clock-in and clock-out times and explain what happened. An administrator reviews it under **Pending corrections**. Approval creates the shift and records the decision in the audit history. If a punch record already exists, use **Request correction** on that shift instead.

## Accounts and navigation

Use **Clock** to return to your time clock and **Change password** to replace an administrator-issued password or update your current one. A password change keeps your current browser signed in and ends your other sessions. Administrators can jump straight to **Admin** and **Reports**.

Under **Admin → People**, administrators can edit names, email addresses, roles, and kiosk credentials, issue a new temporary password, revoke sessions, or remove access. Removing an account disables web and kiosk sign-in and preserves its shifts, corrections, audit history, and reserved email address. Close any open shift before removing the account. Administrators keep their own administrator access when editing their account.

## Shift history and reports

From **Clock**, open **Shift history** for your own time entries or **Correction status** to see which of your requests are pending, approved, or rejected. Shift history uses the configured local date of clock-in, so a shift that crosses midnight belongs to the day it started. The CSV includes the entire selected shift and shows UTC timestamps.

Administrators can choose a person under **Reports** to filter the preview and CSV to that person's work. Reports still apportion time across the local dates worked. Select **Everyone** for the team report. Removed accounts remain available for historical reporting.

## Desk-only deployments

Set `PLAINPUNCH_KIOSK_ENABLED=0` in the Docker Compose `.env` file and run `docker compose up -d --build` to apply it. For a direct Python install, export the same variable in the app and CLI environment. When disabled, `/kiosk` returns 404, account forms and CLI setup skip kiosk credentials, and exports omit the employee-code column. Existing kiosk credentials and historical punch sources stay in SQLite. If you enable the kiosk again, accounts created in desk-only mode can receive an employee code and PIN under **Admin → People → Edit**.

For first-time desk-only setup, use the same `create-admin` command shown above and omit `--employee-code ADMIN`. The CLI prompts for a password.

## Data and backups

All authoritative records live in one SQLite file. Docker uses `/data/plainpunch.sqlite3`; local installations use Flask’s instance directory unless `PLAINPUNCH_DATABASE` is set. The CLI and web app use the same default. For a stable operator-chosen path, set `PLAINPUNCH_DATABASE` to an absolute filename before running either command. Stop writes or use SQLite’s online backup API before copying it. Back up the database and your deployment configuration; never commit either. See [backup and recovery](docs/backup-recovery.md), including the pre-1.1.2 local setup caveat.

CSV export is an interoperability aid, not a complete backup: it excludes passwords, break detail, requests, and audit events.

## Security and privacy

Passwords and kiosk PINs use Werkzeug's scrypt password hashes. State-changing HTTP requests require session-bound CSRF tokens. Cookies are HTTP-only and SameSite=Lax; production deployments should set `PLAINPUNCH_SECURE_COOKIES=1` behind HTTPS. The application makes no third-party analytics or telemetry requests.

PlainPunch is not a payroll processor and does not encode jurisdiction-specific overtime, rounding, leave, scheduling, or record-retention rules. Operators remain responsible for legal review, backups, access control, incident response, and accurate payroll practices.

## Supported platforms

The tested runtime is Python 3.11–3.14 on Linux, macOS, and Windows. Docker deployment targets Linux containers. Modern browsers are supported.

## Project status

**Feature complete for v1.0.** Maintenance prioritizes correctness, security, import/export portability, and a deliberately narrow scope. See [DEVELOPMENT.md](DEVELOPMENT.md), [TESTING.md](TESTING.md), and [SECURITY.md](SECURITY.md).

Released under the [MIT License](LICENSE). Contributions follow [CONTRIBUTING.md](CONTRIBUTING.md).

## More open-source projects

PlainPunch is part of the [Logan Pendragon Forge open-source collection](https://www.loganpendragonforge.com/open-source/).


## Version 1.1.0: reviewed improvements

Add local-date daily/weekly summaries, configurable CSV exports, overlap-safe corrections and revocable administrator sessions.

Admin → Work summaries selects inclusive date ranges (maximum 366 days), daily or Monday-start weekly grouping, CSV columns and separators. UTC interval clipping handles daylight-saving days; breaks and overlapping work are counted once. Correction requests reject invalid/ambiguous wall times, overlapping shifts and duplicate pending requests, with approval-time overlap revalidation. Explicit offset ISO input resolves repeated hours. Punch and correction approval writes serialize through SQLite. Administrator idle expiry and per-user session revocation preserve accounts and audit events. A forward migration adds session_version without removing data. Deployment guidance covers HTTPS, secure cookies, trusted proxies and rate limits; no proxy deployment is claimed. This is a time summary, not a payroll rules engine.

See [deployment controls](docs/deployment-controls.md). Validation includes strict typing, the complete test suite and the 90% coverage gate.


## 1.1.1 — 2026-10-16: Consistent CSV formula neutralization

Apply the same spreadsheet formula neutralization to the legacy administrator CSV export and work-summary CSV export.

Both exports use one CSV cell helper. Text beginning with formula prefixes `=`, `+`, `-` or `@` after leading whitespace, or with tab, carriage return or newline, receives a leading apostrophe. CSV quoting still preserves Unicode, embedded quotes and multiline values. Numeric values keep their types. Prefix neutralization changes export presentation only; stored values, elapsed-time calculations, session authorization, break accounting and correction behavior are preserved. CSV is an interoperability format, not a payroll policy or complete backup.

## Reconcile overnight time across reporting periods

Verify a midnight break and a shift crossing the Sunday to Monday boundary. Daily and weekly reports must each retain 45 minutes on either side.
