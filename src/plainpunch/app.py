"""Flask application factory and HTTP routes."""

from __future__ import annotations

import csv
import io
import os
import secrets
import sqlite3
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from datetime import time as wall_clock
from functools import wraps
from pathlib import Path
from typing import Any, TypeVar, cast
from zoneinfo import ZoneInfo

from flask import (
    Flask,
    Response,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask.typing import ResponseReturnValue
from werkzeug.security import check_password_hash, generate_password_hash

from plainpunch import db as database
from plainpunch.domain import (
    active_break,
    active_entry,
    audit,
    punch,
    seconds_worked,
    utc_now,
    validate_password,
    validate_user_inputs,
)
from plainpunch.reporting import parse_wall_time, validate_date_range, validate_shift, work_summary
from plainpunch.settings import kiosk_enabled

View = TypeVar("View", bound=Callable[..., Any])


def csv_cell(value: Any) -> Any:
    """Keep spreadsheet formula and control prefixes literal in CSV exports."""
    if isinstance(value, str) and (
        value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@"))
    ):
        return "'" + value
    return value


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    app = Flask(__name__)
    default_database = str(Path(app.instance_path) / "plainpunch.sqlite3")
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("PLAINPUNCH_SECRET_KEY", secrets.token_hex(32)),
        DATABASE=os.environ.get("PLAINPUNCH_DATABASE", default_database),
        TIMEZONE=os.environ.get("PLAINPUNCH_TIMEZONE", "UTC"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("PLAINPUNCH_SECURE_COOKIES", "0") == "1",
        MAX_CONTENT_LENGTH=64 * 1024,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        ADMIN_IDLE_SECONDS=int(os.environ.get("PLAINPUNCH_ADMIN_IDLE_SECONDS", "900")),
        KIOSK_ENABLED=kiosk_enabled(),
    )
    if test_config:
        app.config.update(test_config)
    database.init_db(app.config["DATABASE"])
    app.teardown_appcontext(database.close_db)
    register_security(app)
    register_context(app)
    register_routes(app)
    return app


def register_security(app: Flask) -> None:
    @app.before_request
    def load_user_and_check_csrf() -> None:
        if request.endpoint == "kiosk" and not app.config["KIOSK_ENABLED"]:
            abort(404)
        g.user = None
        user_id = session.get("user_id")
        if user_id is not None:
            g.user = database.query_one(
                "SELECT * FROM users WHERE id = ? AND is_active = 1", (user_id,)
            )
        if g.user is not None:
            expired = (
                g.user["is_admin"]
                and time.time() - session.get("last_seen", time.time())
                > app.config["ADMIN_IDLE_SECONDS"]
            )
            if session.get("session_version", 0) != g.user["session_version"] or expired:
                session.clear()
                g.user = None
            else:
                session["last_seen"] = time.time()
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            supplied = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
            expected = session.get("csrf_token")
            if not expected or not supplied or not secrets.compare_digest(expected, supplied):
                abort(400, "Invalid CSRF token")

    @app.context_processor
    def csrf_context() -> dict[str, Any]:
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_urlsafe(32)
        return {"csrf_token": session["csrf_token"]}


def register_context(app: Flask) -> None:
    @app.template_filter("localtime")
    def localtime(value: str | None) -> str:
        if not value:
            return "—"
        converted = datetime.fromisoformat(value).astimezone(ZoneInfo(app.config["TIMEZONE"]))
        return converted.strftime("%b %d, %Y %I:%M %p")

    @app.template_filter("duration")
    def duration(seconds: int) -> str:
        hours, remainder = divmod(seconds, 3600)
        minutes = remainder // 60
        return f"{hours}h {minutes:02d}m"


def login_required(view: View) -> View:
    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if g.user is None:
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return cast(View, wrapped)


def admin_required(view: View) -> View:
    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if g.user is None or not g.user["is_admin"]:
            abort(403)
        return view(*args, **kwargs)

    return cast(View, wrapped)


def begin_account_write() -> sqlite3.Connection:
    db = database.get_db()
    db.execute("BEGIN IMMEDIATE")
    actor = database.query_one(
        "SELECT id FROM users WHERE id=? AND is_active=1 AND session_version=?",
        (g.user["id"], g.user["session_version"]),
    )
    if actor is None:
        abort(403)
    return db


def register_routes(app: Flask) -> None:
    @app.get("/health")
    def health() -> dict[str, str]:
        database.query_one("SELECT 1")
        return {"status": "ok"}

    @app.route("/login", methods=["GET", "POST"])
    def login() -> ResponseReturnValue:
        if request.method == "POST":
            user = database.query_one(
                "SELECT * FROM users WHERE email = ? AND is_active = 1",
                (request.form["email"].strip(),),
            )
            if user and check_password_hash(user["password_hash"], request.form["password"]):
                session.clear()
                session["user_id"] = user["id"]
                session["session_version"] = user["session_version"]
                session["last_seen"] = time.time()
                session.permanent = True
                session["csrf_token"] = secrets.token_urlsafe(32)
                return redirect(url_for("dashboard"))
            flash("Email or password was not recognized.", "error")
        return render_template("login.html")

    @app.post("/logout")
    @login_required
    def logout() -> ResponseReturnValue:
        session.clear()
        return redirect(url_for("login"))

    @app.route("/account/password", methods=["GET", "POST"])
    @login_required
    def change_password() -> ResponseReturnValue:
        if request.method == "POST":
            password = request.form.get("new_password", "")
            try:
                if not check_password_hash(
                    g.user["password_hash"], request.form.get("current_password", "")
                ):
                    raise ValueError("Current password did not match.")
                validate_password(password)
                if password != request.form.get("confirm_password"):
                    raise ValueError("New passwords did not match.")
            except ValueError as error:
                flash(str(error), "error")
            else:
                password_hash = generate_password_hash(password, method="scrypt")
                db = begin_account_write()
                user_id = int(g.user["id"])
                db.execute(
                    "UPDATE users SET password_hash=?, session_version=session_version+1 WHERE id=?",
                    (password_hash, user_id),
                )
                audit(db, user_id, "password_changed", "user", user_id, {})
                db.commit()
                session["session_version"] = g.user["session_version"] + 1
                session["csrf_token"] = secrets.token_urlsafe(32)
                flash("Password changed.", "success")
                return redirect(url_for("dashboard"))
        return render_template("password.html")

    @app.get("/")
    @login_required
    def dashboard() -> str:
        entry = active_entry(database.get_db(), int(g.user["id"]))
        current_break = active_break(database.get_db(), int(entry["id"])) if entry else None
        rows = database.query_all(
            "SELECT * FROM time_entries WHERE user_id = ? ORDER BY clock_in DESC LIMIT 30",
            (g.user["id"],),
        )
        entries = [entry_view(row) for row in rows]
        return render_template(
            "dashboard.html", active=entry, active_break=current_break, entries=entries
        )

    @app.get("/history")
    @login_required
    def history() -> ResponseReturnValue:
        timezone = ZoneInfo(app.config["TIMEZONE"])
        today = datetime.now(timezone).date()
        try:
            start = date.fromisoformat(
                request.args.get("start", (today - timedelta(days=29)).isoformat())
            )
            end = date.fromisoformat(request.args.get("end", today.isoformat()))
            validate_date_range(start, end)
            first = datetime.combine(start, wall_clock.min, timezone).astimezone(UTC)
            last = datetime.combine(end + timedelta(days=1), wall_clock.min, timezone).astimezone(
                UTC
            )
        except (ValueError, OverflowError):
            abort(400, "Choose valid start and end dates in an inclusive range of up to 366 days.")
        rows = database.query_all(
            """SELECT * FROM time_entries WHERE user_id=?
            AND julianday(clock_in) >= julianday(?) AND julianday(clock_in) < julianday(?)
            ORDER BY clock_in DESC, id DESC""",
            (g.user["id"], first.isoformat(), last.isoformat()),
        )
        entries = [entry_view(row) for row in rows]
        if request.args.get("format") == "csv":
            output = io.StringIO(newline="")
            writer = csv.writer(output)
            writer.writerow(["clock_in_utc", "clock_out_utc", "worked_seconds", "source"])
            for entry in entries:
                writer.writerow(
                    [
                        csv_cell(entry["clock_in"]),
                        csv_cell(entry["clock_out"] or ""),
                        entry["worked_seconds"],
                        entry["source"],
                    ]
                )
            return Response(
                output.getvalue(),
                mimetype="text/csv",
                headers={"Content-Disposition": "attachment; filename=plainpunch-my-shifts.csv"},
            )
        return render_template(
            "history.html", entries=entries, start=start, end=end, timezone=timezone.key
        )

    @app.get("/corrections")
    @login_required
    def correction_history() -> ResponseReturnValue:
        try:
            page = int(request.args.get("page", "1"))
            if not 1 <= page <= 2**31:
                raise ValueError
        except ValueError:
            abort(400, "Choose a valid page number.")
        page_size = 50
        items = database.query_all(
            """SELECT proposed_clock_in, proposed_clock_out, status, created_at, reviewed_at
            FROM correction_requests WHERE user_id=? ORDER BY id DESC LIMIT ? OFFSET ?""",
            (g.user["id"], page_size + 1, (page - 1) * page_size),
        )
        return render_template(
            "correction_history.html",
            items=items[:page_size],
            page=page,
            has_next=len(items) > page_size,
        )

    @app.post("/punch/<action>")
    @login_required
    def do_punch(action: str) -> ResponseReturnValue:
        db = begin_account_write()
        try:
            flash(punch(db, int(g.user["id"]), action), "success")
        except ValueError as error:
            db.rollback()
            flash(str(error), "error")
        return redirect(url_for("dashboard"))

    @app.route("/kiosk", methods=["GET", "POST"])
    def kiosk() -> str:
        if request.method == "POST":
            user = database.query_one(
                "SELECT * FROM users WHERE employee_code = ? AND is_active = 1",
                (request.form["employee_code"].strip(),),
            )
            if user is None or not check_password_hash(user["pin_hash"], request.form["pin"]):
                flash("Employee code or PIN was not recognized.", "error")
            else:
                db = database.get_db()
                db.execute("BEGIN IMMEDIATE")
                try:
                    if not database.query_one(
                        "SELECT id FROM users WHERE id=? AND is_active=1 AND employee_code=? AND pin_hash=?",
                        (user["id"], user["employee_code"], user["pin_hash"]),
                    ):
                        raise ValueError("Employee code or PIN was not recognized.")
                    flash(punch(db, int(user["id"]), request.form["action"], "kiosk"), "success")
                except ValueError as error:
                    db.rollback()
                    flash(str(error), "error")
        return render_template("kiosk.html")

    @app.route("/corrections/new", defaults={"entry_id": None}, methods=["GET", "POST"])
    @app.route("/corrections/new/<int:entry_id>", methods=["GET", "POST"])
    @login_required
    def request_correction(entry_id: int | None) -> ResponseReturnValue:
        user_id = int(g.user["id"])
        entry = None
        if entry_id is not None:
            entry = database.query_one(
                "SELECT * FROM time_entries WHERE id = ? AND user_id = ?", (entry_id, user_id)
            )
            if entry is None:
                abort(404)
        if request.method == "POST":
            db = database.get_db()
            try:
                proposed_in = parse_local(
                    request.form.get("clock_in", "").strip(), app.config["TIMEZONE"]
                )
                clock_out = request.form.get("clock_out", "").strip()
                proposed_out = parse_local(clock_out, app.config["TIMEZONE"]) if clock_out else None
                if entry_id is None and (proposed_out is None or proposed_out > utc_now()):
                    raise ValueError("Enter a clock-out time for a shift that has already ended.")
                reason = request.form.get("reason", "").strip()
                if not reason:
                    raise ValueError("Explain why the correction is needed.")
                begin_account_write()
                validate_shift(db, user_id, entry_id, proposed_in, proposed_out)
                if entry_id is None:
                    duplicate = database.query_one(
                        """SELECT id FROM correction_requests
                        WHERE user_id=? AND entry_id IS NULL AND status='pending'
                        AND proposed_clock_in=? AND proposed_clock_out=?""",
                        (user_id, proposed_in, proposed_out),
                    )
                else:
                    duplicate = database.query_one(
                        "SELECT id FROM correction_requests WHERE entry_id=? AND status='pending'",
                        (entry_id,),
                    )
                if duplicate:
                    raise ValueError("A correction for this shift is already pending.")
            except ValueError as error:
                db.rollback()
                flash(str(error), "error")
            else:
                cursor = db.execute(
                    "INSERT INTO correction_requests(entry_id, user_id, proposed_clock_in, proposed_clock_out, reason, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        entry_id,
                        user_id,
                        proposed_in,
                        proposed_out,
                        reason,
                        utc_now(),
                    ),
                )
                audit(
                    db,
                    user_id,
                    "correction_requested",
                    "correction_request",
                    cursor.lastrowid,
                    {"entry_id": entry_id},
                )
                db.commit()
                flash("Correction submitted for review.", "success")
                return redirect(url_for("dashboard"))
        return render_template("correction.html", entry=entry, local_input=local_input)

    @app.get("/admin")
    @admin_required
    def admin() -> str:
        users = database.query_all("SELECT * FROM users ORDER BY name")
        corrections = database.query_all(
            "SELECT c.*, u.name FROM correction_requests c JOIN users u ON u.id = c.user_id WHERE c.status = 'pending' ORDER BY c.created_at"
        )
        audit_rows = database.query_all(
            "SELECT a.*, u.name AS actor_name FROM audit_events a LEFT JOIN users u ON u.id = a.actor_id ORDER BY a.created_at DESC LIMIT 100"
        )
        return render_template(
            "admin.html", users=users, corrections=corrections, audit_rows=audit_rows
        )

    @app.post("/admin/users")
    @admin_required
    def create_user() -> ResponseReturnValue:
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        use_kiosk = app.config["KIOSK_ENABLED"]
        code = request.form.get("employee_code", "").strip() if use_kiosk else None
        pin = request.form.get("pin", "") if use_kiosk else None
        try:
            validate_user_inputs(name, email, code, password, pin)
        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("admin"))
        password_hash = generate_password_hash(password, method="scrypt")
        pin_hash = generate_password_hash(pin, method="scrypt") if pin is not None else ""
        db = begin_account_write()
        try:
            cursor = db.execute(
                "INSERT INTO users(name, email, employee_code, password_hash, pin_hash, is_admin, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    name,
                    email,
                    code if code is not None else secrets.token_hex(16),
                    password_hash,
                    pin_hash,
                    int(request.form.get("is_admin") == "1"),
                    utc_now(),
                ),
            )
            audit(
                db,
                int(g.user["id"]),
                "user_created",
                "user",
                cursor.lastrowid,
                {"email": email},
            )
            db.commit()
            flash("User created.", "success")
        except sqlite3.IntegrityError as error:
            db.rollback()
            if error.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE:
                flash("That email or employee code is already in use.", "error")
            else:
                raise
        return redirect(url_for("admin"))

    @app.route("/admin/users/<int:user_id>/edit", methods=["GET", "POST"])
    @admin_required
    def edit_user(user_id: int) -> ResponseReturnValue:
        db = begin_account_write() if request.method == "POST" else database.get_db()
        user = database.query_one("SELECT * FROM users WHERE id=? AND is_active=1", (user_id,))
        if user is None:
            abort(404)
        own_account = user_id == g.user["id"]
        if request.method == "POST":
            use_kiosk = app.config["KIOSK_ENABLED"]
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip()
            code = request.form.get("employee_code", "").strip() if use_kiosk else None
            pin = request.form.get("pin", "") if use_kiosk else ""
            pin_to_validate = pin if use_kiosk and (pin or not user["pin_hash"]) else None
            password = request.form.get("password", "") if not own_account else ""
            is_admin = int(own_account or request.form.get("is_admin") == "1")
            try:
                validate_user_inputs(name, email, code, password or None, pin_to_validate)
                new_password = (
                    generate_password_hash(password, method="scrypt")
                    if password
                    else user["password_hash"]
                )
                new_pin = generate_password_hash(pin, method="scrypt") if pin else user["pin_hash"]
                revoke = bool(
                    password or pin or email != user["email"] or is_admin != user["is_admin"]
                )
                db.execute(
                    """UPDATE users SET name=?, email=?, employee_code=?, password_hash=?,
                    pin_hash=?, is_admin=?, session_version=session_version+? WHERE id=?""",
                    (
                        name,
                        email,
                        code if code is not None else user["employee_code"],
                        new_password,
                        new_pin,
                        is_admin,
                        int(revoke),
                        user_id,
                    ),
                )
            except ValueError as error:
                db.rollback()
                flash(str(error), "error")
            except sqlite3.IntegrityError as error:
                db.rollback()
                if error.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_UNIQUE:
                    raise
                flash("That email or employee code is already in use.", "error")
            else:
                audit(
                    db,
                    int(g.user["id"]),
                    "user_updated",
                    "user",
                    user_id,
                    {
                        "administrator": bool(is_admin),
                        "password_reset": bool(password),
                        "pin_reset": bool(pin),
                    },
                )
                db.commit()
                flash("Account updated.", "success")
                if own_account and revoke:
                    session["session_version"] = user["session_version"] + 1
                return redirect(url_for("admin"))
        return render_template("edit_user.html", user=user, own_account=own_account)

    @app.route("/admin/users/<int:user_id>/remove", methods=["GET", "POST"])
    @admin_required
    def remove_user(user_id: int) -> ResponseReturnValue:
        db = begin_account_write() if request.method == "POST" else database.get_db()
        user = database.query_one("SELECT * FROM users WHERE id=? AND is_active=1", (user_id,))
        if user is None:
            abort(404)
        if user_id == g.user["id"]:
            abort(403)
        if request.method == "POST":
            if active_entry(db, user_id):
                db.rollback()
                flash("Close the person's open shift before removing their account.", "error")
            else:
                db.execute(
                    "UPDATE users SET is_active=0, session_version=session_version+1 WHERE id=?",
                    (user_id,),
                )
                audit(db, int(g.user["id"]), "user_removed", "user", user_id, {})
                db.commit()
                flash("Account removed. Time records and audit history were kept.", "success")
            return redirect(url_for("admin"))
        return render_template("remove_user.html", user=user)

    @app.post("/admin/corrections/<int:correction_id>/<decision>")
    @admin_required
    def review_correction(correction_id: int, decision: str) -> ResponseReturnValue:
        if decision not in {"approved", "rejected"}:
            abort(404)
        db = begin_account_write()
        correction = db.execute(
            "SELECT * FROM correction_requests WHERE id = ? AND status = 'pending'",
            (correction_id,),
        ).fetchone()
        if correction is None:
            abort(404)
        entry_id = correction["entry_id"]
        clock_in = correction["proposed_clock_in"]
        clock_out = correction["proposed_clock_out"]
        detail: dict[str, Any] = {"entry_id": entry_id}
        if decision == "approved":
            try:
                if clock_out is None and not database.query_one(
                    "SELECT id FROM users WHERE id=? AND is_active=1", (correction["user_id"],)
                ):
                    raise ValueError("A correction cannot reopen a shift for a removed account.")
                validate_shift(db, int(correction["user_id"]), entry_id, clock_in, clock_out)
            except ValueError as error:
                db.rollback()
                flash(str(error), "error")
                return redirect(url_for("admin"))
            before = None
            if entry_id is None:
                cursor = db.execute(
                    "INSERT INTO time_entries(user_id, clock_in, clock_out, source) "
                    "VALUES (?, ?, ?, 'web')",
                    (correction["user_id"], clock_in, clock_out),
                )
                entry_id = cursor.lastrowid
            else:
                original = db.execute(
                    "SELECT clock_in, clock_out FROM time_entries WHERE id = ?", (entry_id,)
                ).fetchone()
                before = dict(original)
                db.execute(
                    "UPDATE time_entries SET clock_in = ?, clock_out = ? WHERE id = ?",
                    (clock_in, clock_out, entry_id),
                )
            detail = {
                "entry_id": entry_id,
                "before": before,
                "after": {"clock_in": clock_in, "clock_out": clock_out},
            }
        db.execute(
            "UPDATE correction_requests SET entry_id = ?, status = ?, reviewer_id = ?, "
            "reviewer_note = ?, reviewed_at = ? WHERE id = ?",
            (
                entry_id,
                decision,
                g.user["id"],
                request.form.get("reviewer_note", "").strip(),
                utc_now(),
                correction_id,
            ),
        )
        audit(
            db,
            int(g.user["id"]),
            f"correction_{decision}",
            "correction_request",
            correction_id,
            detail,
        )
        db.commit()
        flash(f"Correction {decision}.", "success")
        return redirect(url_for("admin"))

    @app.post("/admin/users/<int:user_id>/revoke-sessions")
    @admin_required
    def revoke_sessions(user_id: int) -> ResponseReturnValue:
        db = begin_account_write()
        if not db.execute("SELECT id FROM users WHERE id=?", (user_id,)).fetchone():
            abort(404)
        db.execute("UPDATE users SET session_version=session_version+1 WHERE id=?", (user_id,))
        audit(db, int(g.user["id"]), "sessions_revoked", "user", user_id, {})
        db.commit()
        flash("Existing sessions revoked. The person can sign in again.", "success")
        return redirect(url_for("admin"))

    @app.get("/admin/reports")
    @admin_required
    def reports() -> ResponseReturnValue:
        today = datetime.now(ZoneInfo(app.config["TIMEZONE"])).date()
        people = database.query_all(
            "SELECT id, name, email, is_active FROM users ORDER BY name, id"
        )
        try:
            start = date.fromisoformat(
                request.args.get("start", (today - timedelta(days=6)).isoformat())
            )
            end = date.fromisoformat(request.args.get("end", today.isoformat()))
            group = request.args.get("group", "daily")
            person = request.args.get("person")
            user_id = int(person) if person else None
            if user_id is not None and all(user["id"] != user_id for user in people):
                raise ValueError("Choose an existing person.")
            rows = work_summary(
                database.get_db(), start, end, app.config["TIMEZONE"], group, user_id=user_id
            )
            allowed = ["name", "period", "worked_seconds", "hours"]
            if app.config["KIOSK_ENABLED"]:
                allowed.insert(0, "employee_code")
            columns = request.args.getlist("columns") or allowed
            if len(set(columns)) != len(columns) or any(
                column not in allowed for column in columns
            ):
                raise ValueError("Select unique supported CSV columns.")
        except ValueError as error:
            abort(400, str(error))
        except OverflowError:
            abort(400, "Choose valid start and end dates.")
        delimiter = "semicolon" if request.args.get("delimiter") == "semicolon" else "comma"
        if request.args.get("format") == "csv":
            output = io.StringIO(newline="")
            writer = csv.writer(output, delimiter=";" if delimiter == "semicolon" else ",")
            writer.writerow(columns)
            for row in rows:
                values = [row[column] for column in columns]
                writer.writerow([csv_cell(value) for value in values])
            return Response(
                output.getvalue(),
                mimetype="text/csv",
                headers={"Content-Disposition": "attachment; filename=plainpunch-summary.csv"},
            )
        return render_template(
            "reports.html",
            rows=rows,
            has_work=any(row["worked_seconds"] for row in rows),
            start=start,
            end=end,
            group=group,
            columns=allowed,
            selected_columns=columns,
            delimiter=delimiter,
            timezone=app.config["TIMEZONE"],
            people=people,
            user_id=user_id,
        )

    @app.get("/admin/export.csv")
    @admin_required
    def export_csv() -> ResponseReturnValue:
        rows = database.query_all(
            """SELECT e.*, u.name, CASE WHEN u.pin_hash <> '' THEN u.employee_code ELSE '' END
            AS employee_code FROM time_entries e JOIN users u ON u.id = e.user_id ORDER BY e.clock_in"""
        )
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        headings = ["name", "clock_in_utc", "clock_out_utc", "worked_seconds", "source"]
        use_kiosk = app.config["KIOSK_ENABLED"]
        if use_kiosk:
            headings.insert(0, "employee_code")
        writer.writerow(headings)
        for row in rows:
            breaks = database.query_all("SELECT * FROM breaks WHERE entry_id = ?", (row["id"],))
            values = [
                row["name"],
                row["clock_in"],
                row["clock_out"] or "",
                seconds_worked(row["clock_in"], row["clock_out"], breaks),
                row["source"],
            ]
            if use_kiosk:
                values.insert(0, row["employee_code"])
            writer.writerow([csv_cell(value) for value in values])
        return Response(
            output.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=plainpunch-export.csv"},
        )

    def entry_view(row: Any) -> dict[str, Any]:
        breaks = database.query_all("SELECT * FROM breaks WHERE entry_id = ?", (row["id"],))
        return {
            **dict(row),
            "worked_seconds": seconds_worked(row["clock_in"], row["clock_out"], breaks),
        }


def parse_local(value: str, timezone: str) -> str:
    return parse_wall_time(value, timezone)


def local_input(value: str | None, timezone: str = "UTC") -> str:
    if not value:
        return ""
    return datetime.fromisoformat(value).astimezone(ZoneInfo(timezone)).strftime("%Y-%m-%dT%H:%M")
