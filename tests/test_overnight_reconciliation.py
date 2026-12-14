from contextlib import closing
from datetime import date

from plainpunch.db import connect
from plainpunch.reporting import work_summary


def test_break_across_midnight_reconciles_daily_and_weekly(app):
    with closing(connect(app.config["DATABASE"])) as db, db:
        entry = db.execute(
            "INSERT INTO time_entries(user_id,clock_in,clock_out,source) VALUES(2,?,?,'web')",
            ("2026-12-14T04:00:00+00:00", "2026-12-14T06:00:00+00:00"),
        ).lastrowid
        db.execute(
            "INSERT INTO breaks(entry_id,started_at,ended_at) VALUES(?,?,?)",
            (entry, "2026-12-14T04:45:00+00:00", "2026-12-14T05:15:00+00:00"),
        )
        for group in ["daily", "weekly"]:
            rows = work_summary(
                db, date(2026, 12, 13), date(2026, 12, 14), "America/New_York", group, user_id=2
            )
            assert [r["worked_seconds"] for r in rows] == [2700, 2700]
