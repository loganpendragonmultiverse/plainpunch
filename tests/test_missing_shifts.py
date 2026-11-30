import json

from plainpunch.db import connect, init_db
from tests.conftest import csrf, login

PATH = "/corrections/new"


def test_missing_shift_submission_and_review(client, app):
    assert client.get(PATH).status_code == 302
    login(client)
    assert b"Request a missing shift" in client.get("/").data
    token = csrf(client, PATH)
    form = {
        "csrf_token": token,
        "clock_in": "2025-10-20T09:00",
        "clock_out": "2025-10-20T17:00",
        "reason": "Missed the morning punch",
    }
    assert b"already ended" in client.post(PATH, data={**form, "clock_out": ""}).data
    assert b"Explain why" in client.post(PATH, data={**form, "reason": " "}).data
    assert client.post(PATH, data=form).status_code == 302
    assert b"already pending" in client.post(PATH, data=form).data
    assert client.post(PATH, data={**form, "clock_in": "2025-10-20T10:00"}).status_code == 302
    assert (
        client.post(
            PATH,
            data={**form, "clock_in": "2025-10-21T09:00", "clock_out": "2025-10-21T17:00"},
        ).status_code
        == 302
    )
    assert (
        client.post("/admin/corrections/1/approved", data={"csrf_token": token}).status_code == 403
    )
    with connect(app.config["DATABASE"]) as db:
        assert db.execute("SELECT count(*) FROM time_entries").fetchone()[0] == 0
        assert (
            db.execute("SELECT entry_id FROM correction_requests WHERE id=1").fetchone()[0] is None
        )

    login(client, "admin@example.test", "long-test-password")
    assert b"Missing shift" in client.get("/admin").data
    review = {"csrf_token": csrf(client, "/admin"), "reviewer_note": "Reviewed"}
    assert client.post("/admin/corrections/1/approved", data=review).status_code == 302
    assert client.post("/admin/corrections/1/approved", data=review).status_code == 404
    response = client.post("/admin/corrections/2/approved", data=review, follow_redirects=True)
    assert b"overlaps another shift" in response.data
    assert client.post("/admin/corrections/3/rejected", data=review).status_code == 302
    with connect(app.config["DATABASE"]) as db:
        entries = db.execute("SELECT * FROM time_entries").fetchall()
        assert len(entries) == 1
        entry = entries[0]
        assert (entry["user_id"], entry["clock_in"], entry["clock_out"]) == (
            2,
            "2025-10-20T09:00:00+00:00",
            "2025-10-20T17:00:00+00:00",
        )
        requests = db.execute(
            "SELECT status, entry_id, reviewer_id FROM correction_requests ORDER BY id"
        ).fetchall()
        assert [tuple(row) for row in requests] == [
            ("approved", entry["id"], 1),
            ("pending", None, None),
            ("rejected", None, 1),
        ]
        event = db.execute(
            "SELECT actor_id, detail_json FROM audit_events WHERE action='correction_approved'"
        ).fetchone()
        assert event["actor_id"] == 1
        assert json.loads(event["detail_json"]) == {
            "entry_id": entry["id"],
            "before": None,
            "after": {"clock_in": entry["clock_in"], "clock_out": entry["clock_out"]},
        }


def test_legacy_database_upgrade_preserves_correction_and_review(app):
    path = app.config["DATABASE"]
    with connect(path) as db:
        db.executescript(
            """
            DROP TABLE correction_requests;
            CREATE TABLE correction_requests (
              id INTEGER PRIMARY KEY,
              entry_id INTEGER NOT NULL REFERENCES time_entries(id),
              user_id INTEGER NOT NULL REFERENCES users(id),
              proposed_clock_in TEXT NOT NULL,
              proposed_clock_out TEXT,
              reason TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT 'pending',
              reviewer_id INTEGER REFERENCES users(id),
              reviewer_note TEXT,
              created_at TEXT NOT NULL,
              reviewed_at TEXT
            );
            CREATE INDEX idx_corrections_status ON correction_requests(status, created_at);
            INSERT INTO time_entries VALUES (10,2,'2025-10-21T09:00:00+00:00',NULL,'web');
            INSERT INTO breaks VALUES (7,10,'2025-10-21T12:00:00+00:00',NULL);
            INSERT INTO correction_requests VALUES (
                4,10,2,'2025-10-21T09:00:00+00:00',NULL,'Earlier clock-in',
                'approved',1,'Confirmed','2025-10-21T09:30:00+00:00','2025-10-21T10:00:00+00:00'
            );
            """
        )
        original = tuple(db.execute("SELECT * FROM correction_requests").fetchone())
    init_db(path)
    init_db(path)
    with connect(path) as db:
        assert tuple(db.execute("SELECT * FROM correction_requests").fetchone()) == original
        assert db.execute("SELECT entry_id FROM breaks WHERE id=7").fetchone()[0] == 10
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        column = next(
            row
            for row in db.execute("PRAGMA table_info(correction_requests)")
            if row["name"] == "entry_id"
        )
        assert column["notnull"] == 0
