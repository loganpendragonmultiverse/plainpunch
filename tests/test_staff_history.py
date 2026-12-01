import csv
import io
from contextlib import closing

from plainpunch.db import connect
from tests.conftest import login


def test_shift_history_uses_local_clock_in_date_and_only_exports_own_shifts(app, client):
    app.config["TIMEZONE"] = "America/New_York"
    with closing(connect(app.config["DATABASE"])) as db, db:
        db.executemany(
            "INSERT INTO time_entries(user_id,clock_in,clock_out,source) VALUES(?,?,?,'web')",
            [
                (2, "2026-03-08T04:59:59+00:00", "2026-03-08T05:00:00+00:00"),
                (2, "2026-03-08T05:00:00+00:00", "2026-03-09T05:00:00+00:00"),
                (2, "2026-03-09T04:00:00+00:00", "2026-03-09T06:00:00+00:00"),
                (1, "2026-03-08T06:00:00+00:00", "2026-03-08T07:00:00+00:00"),
            ],
        )
        db.execute(
            "INSERT INTO breaks(entry_id,started_at,ended_at) VALUES(2,?,?)",
            ("2026-03-08T12:00:00+00:00", "2026-03-08T12:30:00+00:00"),
        )
    path = "/history?start=2026-03-08&end=2026-03-08"
    assert client.get(path).location == "/login"
    login(client)
    dashboard = client.get("/").data
    assert b'href="/history"' in dashboard
    body = client.get(path).data
    assert b'/corrections/new/2"' in body
    assert all(f'/corrections/new/{key}"'.encode() not in body for key in (1, 3, 4))
    result = client.get(path + "&format=csv")
    assert "plainpunch-my-shifts.csv" in result.headers["Content-Disposition"]
    assert list(csv.reader(io.StringIO(result.get_data(as_text=True)))) == [
        ["clock_in_utc", "clock_out_utc", "worked_seconds", "source"],
        ["2026-03-08T05:00:00+00:00", "2026-03-09T05:00:00+00:00", "84600", "web"],
    ]
    assert b"No shifts started" in client.get("/history?start=2026-01-01&end=2026-01-01").data
    assert client.get("/history?start=2025-01-01&end=2026-03-08").status_code == 400
    assert client.get("/history?start=invalid").status_code == 400


def test_correction_history_shows_own_status_and_pages_without_review_notes(app, client):
    assert client.get("/corrections").location == "/login"
    login(client)
    assert b"You have no correction requests yet" in client.get("/corrections").data
    with closing(connect(app.config["DATABASE"])) as db, db:
        db.executemany(
            """INSERT INTO correction_requests(user_id,proposed_clock_in,proposed_clock_out,
            reason,status,reviewer_note,reviewed_at,created_at) VALUES(?,?,?,?,?,?,?,?)""",
            [
                (
                    user_id,
                    "2026-03-01T08:00:00+00:00",
                    "2026-03-01T17:00:00+00:00",
                    "test correction",
                    status,
                    "admin-only review note",
                    "2026-03-02T10:00:00+00:00" if status != "pending" else None,
                    created_at,
                )
                for user_id, status, created_at in [
                    (2, "rejected", "2026-03-01T18:00:00+00:00"),
                    (2, "approved", "2026-03-02T10:00:00+00:00"),
                    *[(2, "pending", "2026-03-02T10:00:00+00:00")] * 49,
                    (1, "approved", "2025-01-01T00:00:00+00:00"),
                ]
            ],
        )
    first = client.get("/corrections").data
    assert b"Pending" in first and b"Approved" in first and b"Rejected" not in first
    assert b"2025" not in first and b"admin-only review note" not in first
    assert b"Older requests" in first
    second = client.get("/corrections?page=2").data
    assert b"Rejected" in second and b"Newer requests" in second
    assert client.get("/corrections?page=-1").status_code == 400
    assert client.get("/corrections?page=oops").status_code == 400


def test_admin_report_filters_preview_and_csv_to_one_person(app, client):
    with closing(connect(app.config["DATABASE"])) as db, db:
        db.executemany(
            "INSERT INTO time_entries(user_id,clock_in,clock_out,source) VALUES(?,?,?,'web')",
            [
                (1, "2026-03-08T09:00:00+00:00", "2026-03-08T12:00:00+00:00"),
                (2, "2026-03-08T10:00:00+00:00", "2026-03-08T12:00:00+00:00"),
            ],
        )
        db.execute("UPDATE users SET is_active=0 WHERE id=2")
    login(client, "admin@example.test", "long-test-password")
    path = "/admin/reports?start=2026-03-08&end=2026-03-08"
    body = client.get(path + "&person=2").data
    assert b'<option value="2" selected>' in body and b"Removed" in body
    assert b"<td>Worker</td>" in body and b"<td>Admin</td>" not in body
    params = "&format=csv&columns=name&columns=worked_seconds&delimiter=semicolon"
    report = client.get(path + "&person=2" + params).get_data(as_text=True).splitlines()
    assert report == ["name;worked_seconds", "Worker;7200"]
    report = client.get(path + params).get_data(as_text=True).splitlines()
    assert report == ["name;worked_seconds", "Admin;10800", "Worker;7200"]
    assert client.get(path + "&person=999").status_code == 400
