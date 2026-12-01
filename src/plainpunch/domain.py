"""Time-clock domain operations."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any, cast

from .reporting import instant, merge_intervals


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def audit(
    db: sqlite3.Connection,
    actor_id: int | None,
    action: str,
    subject_type: str,
    subject_id: int | None,
    detail: dict[str, Any],
) -> None:
    db.execute(
        "INSERT INTO audit_events(actor_id, action, subject_type, subject_id, detail_json, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (actor_id, action, subject_type, subject_id, json.dumps(detail, sort_keys=True), utc_now()),
    )


def active_entry(db: sqlite3.Connection, user_id: int) -> sqlite3.Row | None:
    return cast(
        sqlite3.Row | None,
        db.execute(
            "SELECT * FROM time_entries WHERE user_id = ? AND clock_out IS NULL ORDER BY id DESC LIMIT 1",
            (user_id,),
        ).fetchone(),
    )


def active_break(db: sqlite3.Connection, entry_id: int) -> sqlite3.Row | None:
    return cast(
        sqlite3.Row | None,
        db.execute(
            "SELECT * FROM breaks WHERE entry_id = ? AND ended_at IS NULL ORDER BY id DESC LIMIT 1",
            (entry_id,),
        ).fetchone(),
    )


def punch(db: sqlite3.Connection, user_id: int, action: str, source: str = "web") -> str:
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    now = utc_now()
    entry = active_entry(db, user_id)
    if action == "clock-in":
        if entry:
            raise ValueError("You are already clocked in.")
        cursor = db.execute(
            "INSERT INTO time_entries(user_id, clock_in, source) VALUES (?, ?, ?)",
            (user_id, now, source),
        )
        audit(db, user_id, "clock_in", "time_entry", cursor.lastrowid, {"source": source})
        message = "Clocked in."
    elif action == "clock-out":
        if not entry:
            raise ValueError("You are not clocked in.")
        current_break = active_break(db, int(entry["id"]))
        if current_break:
            db.execute("UPDATE breaks SET ended_at = ? WHERE id = ?", (now, current_break["id"]))
            audit(db, user_id, "break_end", "break", int(current_break["id"]), {"automatic": True})
        db.execute("UPDATE time_entries SET clock_out = ? WHERE id = ?", (now, entry["id"]))
        audit(db, user_id, "clock_out", "time_entry", int(entry["id"]), {"source": source})
        message = "Clocked out."
    elif action == "break-start":
        if not entry:
            raise ValueError("Clock in before starting a break.")
        if active_break(db, int(entry["id"])):
            raise ValueError("A break is already active.")
        cursor = db.execute(
            "INSERT INTO breaks(entry_id, started_at) VALUES (?, ?)", (entry["id"], now)
        )
        audit(db, user_id, "break_start", "break", cursor.lastrowid, {})
        message = "Break started."
    elif action == "break-end":
        if not entry:
            raise ValueError("There is no active shift.")
        current_break = active_break(db, int(entry["id"]))
        if not current_break:
            raise ValueError("There is no active break.")
        db.execute("UPDATE breaks SET ended_at = ? WHERE id = ?", (now, current_break["id"]))
        audit(db, user_id, "break_end", "break", int(current_break["id"]), {})
        message = "Break ended."
    else:
        raise ValueError("Unknown punch action.")
    db.commit()
    return message


def seconds_worked(clock_in: str, clock_out: str | None, breaks: list[sqlite3.Row]) -> int:
    start = instant(clock_in)
    end = instant(clock_out) if clock_out else datetime.now(UTC)
    spans = merge_intervals(
        [
            (
                max(start, instant(str(item["started_at"]))),
                min(end, instant(str(item["ended_at"])) if item["ended_at"] else end),
            )
            for item in breaks
        ]
    )
    return max(
        0, int((end - start).total_seconds() - sum((b - a).total_seconds() for a, b in spans))
    )


def validate_password(password: str) -> None:
    if len(password) < 12:
        raise ValueError("Password must be at least 12 characters.")


def validate_user_inputs(
    name: str, email: str, employee_code: str | None, password: str | None, pin: str | None
) -> None:
    """Validate account fields being set, including credentials when supplied."""
    if not (name.strip() and email.strip()):
        raise ValueError("Name and email are required.")
    if employee_code is not None and not employee_code.strip():
        raise ValueError("Employee code is required.")
    if password is not None:
        validate_password(password)
    if pin is not None and not (4 <= len(pin) <= 12 and pin.isascii() and pin.isdigit()):
        raise ValueError("PIN must contain 4 to 12 digits.")
