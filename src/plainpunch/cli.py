"""Command-line administration for PlainPunch."""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from getpass import getpass
from pathlib import Path

from flask import Flask
from werkzeug.security import generate_password_hash

from plainpunch.db import connect, init_db
from plainpunch.domain import audit, utc_now, validate_user_inputs
from plainpunch.settings import kiosk_enabled


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="plainpunch")
    result.add_argument(
        "--database",
        default=os.environ.get(
            "PLAINPUNCH_DATABASE",
            str(Path(Flask("plainpunch.app").instance_path) / "plainpunch.sqlite3"),
        ),
        help="SQLite database path",
    )
    commands = result.add_subparsers(dest="command", required=True)
    commands.add_parser("init-db", help="Create or upgrade the database schema")
    admin = commands.add_parser("create-admin", help="Create the first administrator")
    admin.add_argument("--name", required=True)
    admin.add_argument("--email", required=True)
    admin.add_argument("--employee-code", required=kiosk_enabled())
    admin.add_argument("--password")
    admin.add_argument("--pin")
    return result


def main(arguments: list[str] | None = None) -> int:
    options = parser().parse_args(arguments)
    init_db(options.database)
    if options.command == "init-db":
        print(f"Initialized {options.database}")
        return 0
    password = options.password or getpass("Password: ")
    use_kiosk = kiosk_enabled()
    employee_code = options.employee_code if use_kiosk else None
    pin = (options.pin or getpass("Kiosk PIN: ")) if use_kiosk else None
    try:
        validate_user_inputs(options.name, options.email, employee_code, password, pin)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    db = connect(options.database)
    try:
        cursor = db.execute(
            "INSERT INTO users(name, email, employee_code, password_hash, pin_hash, is_admin, created_at) VALUES (?, ?, ?, ?, ?, 1, ?)",
            (
                options.name.strip(),
                options.email.strip(),
                employee_code.strip() if employee_code is not None else secrets.token_hex(16),
                generate_password_hash(password, method="scrypt"),
                generate_password_hash(pin, method="scrypt") if pin is not None else "",
                utc_now(),
            ),
        )
        audit(
            db,
            None,
            "bootstrap_admin_created",
            "user",
            cursor.lastrowid,
            {"email": options.email.strip()},
        )
        db.commit()
    finally:
        db.close()
    print(f"Created administrator {options.email}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
