# Changelog

## Unreleased · December 14, 2026

- Reconcile overnight time across reporting periods.

## [Unreleased]

## [1.4.0] - 2026-12-01

### Added

- Let employees filter their own shift history by clock-in date and download the selected entries as CSV.
- Show employees the status and review dates of their own correction requests.
- Let administrators filter work-summary previews and CSV downloads to one person.

## [1.3.0] - 2026-12-01

### Added

- Add Clock, Admin, and Reports to the main navigation, with password changes available to any signed-in user.
- Let administrators edit accounts, reset passwords, and remove access while preserving time records and audit history.
- Add `PLAINPUNCH_KIOSK_ENABLED=0` for desktop-only operation. It disables the kiosk endpoint and removes employee-code and PIN inputs from account setup.

### Changed

- Update the CodeQL action and expand the supported Gunicorn range through 27.x.

## [1.2.0] - 2026-11-29

### Added

- Employees can request a completed missing shift from their dashboard using the actual clock-in and clock-out times. An administrator can approve or reject it, with an audit record of the decision (#16).
- Existing SQLite databases upgrade in place and retain previous correction requests and decisions.

### Fixed

- Make Export CSV and Work summaries readable on the Admin page, with visible keyboard focus and room to wrap on narrow screens (#13).

### Improved

- Keep selected CSV columns and separator when previewing a work summary.
- Show a clear message when the selected date range has no work.

## [1.1.2] - 2026-10-21

### Fixed

- Make the bootstrap CLI use the same default SQLite path as the web app, including installed virtual environments. Explicit database paths remain unchanged; existing files are never moved or merged.
- Enforce the existing password/PIN and nonblank account rules on server-side account creation as well as CLI bootstrap.
- Include deployment and backup/recovery guides in the installed wheel.

### Verification

- Add synthetic default bootstrap/login and online backup/restore acceptance, including approved corrections, before/after audit records, breaks, session revisions and CSV access.


## 1.1.1 - 2026-10-16

- Apply the same spreadsheet formula neutralization to the legacy administrator CSV export and work-summary CSV export.
- Add synthetic regression coverage and packaged development/testing documentation.

All notable changes follow [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and semantic versioning.

## [1.0.0] - 2026-08-03

### Added

- Employee web sign-in, explicit shift and break punches, and personal history.
- Shared kiosk with employee code and PIN authentication.
- Correction requests with administrator approval, rejection, and before/after audit evidence.
- User creation, CSV export, UTC storage, configurable timezone display, Docker deployment, and health check.
- CSRF protection, scrypt credentials, secure-cookie controls, community files, tests, CI, CodeQL, and release automation.

[1.0.0]: https://github.com/loganpendragonmultiverse/plainpunch/releases/tag/v1.0.0


## Version 1.1.0: reviewed improvements

Add local-date daily/weekly summaries, configurable CSV exports, overlap-safe corrections and revocable administrator sessions.

Admin → Work summaries selects inclusive date ranges (maximum 366 days), daily or Monday-start weekly grouping, CSV columns and separators. UTC interval clipping handles daylight-saving days; breaks and overlapping work are counted once. Correction requests reject invalid/ambiguous wall times, overlapping shifts and duplicate pending requests, with approval-time overlap revalidation. Explicit offset ISO input resolves repeated hours. Punch and correction approval writes serialize through SQLite. Administrator idle expiry and per-user session revocation preserve accounts and audit events. A forward migration adds session_version without removing data. Deployment guidance covers HTTPS, secure cookies, trusted proxies and rate limits; no proxy deployment is claimed. This is a time summary, not a payroll rules engine.

See [deployment controls](docs/deployment-controls.md). Validation includes strict typing, the complete test suite and the 90% coverage gate.
