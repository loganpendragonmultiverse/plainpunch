from contextlib import closing

from plainpunch.cli import main
from plainpunch.db import connect
from tests.conftest import csrf, login


def test_navigation_and_password_change(app, client):
    path = "/account/password"
    assert client.get(path).location == "/login"
    second_browser = app.test_client()
    login(client)
    login(second_browser)
    dashboard = client.get("/").data
    assert b'aria-current="page">Clock' in dashboard
    assert path.encode() in dashboard
    assert b'href="/admin"' not in dashboard
    assert b'href="/admin/reports"' not in dashboard
    new_password = "a-new-worker-password"
    form = {
        "csrf_token": csrf(client, path),
        "current_password": "worker-test-password",
        "new_password": new_password,
        "confirm_password": new_password,
    }
    assert client.post(path, data={**form, "csrf_token": ""}).status_code == 400
    assert b"did not match" in client.post(path, data={**form, "current_password": "wrong"}).data
    assert b"at least 12" in client.post(path, data={**form, "new_password": "short"}).data
    assert (
        b"New passwords did not match"
        in client.post(path, data={**form, "confirm_password": "other"}).data
    )
    assert client.post(path, data=form).location == "/"
    assert client.get("/").status_code == 200
    assert second_browser.get("/").location == "/login"
    login(second_browser)
    assert second_browser.get("/").location == "/login"
    login(second_browser, password=new_password)
    assert second_browser.get("/").status_code == 200
    with closing(connect(app.config["DATABASE"])) as db:
        event = db.execute("SELECT * FROM audit_events WHERE action='password_changed'").fetchone()
        assert (event["actor_id"], event["subject_id"], event["detail_json"]) == (2, 2, "{}")


def test_admin_changes_and_removes_account_without_losing_records(app, client):
    worker = app.test_client()
    login(worker)
    edit = "/admin/users/2/edit"
    remove = "/admin/users/2/remove"
    assert worker.get(edit).status_code == 403
    assert worker.get(remove).status_code == 403
    login(client, "admin@example.test", "long-test-password")
    for location, label in (("/admin", b"Admin"), ("/admin/reports", b"Reports")):
        page = client.get(location).data
        assert b'aria-current="page">' + label in page
        assert b'href="/">Clock' in page
    assert b"worker@example.test" in client.get(edit).data
    form = {
        "csrf_token": csrf(client, edit),
        "name": "Updated Worker",
        "email": "updated@example.test",
        "employee_code": "W2",
        "password": "new-temporary-password",
        "pin": "4321",
        "is_admin": "1",
    }
    assert b"already in use" in client.post(edit, data={**form, "email": "admin@example.test"}).data
    assert b"4 to 12 digits" in client.post(edit, data={**form, "pin": "x"}).data
    assert client.post(edit, data=form).location == "/admin"
    assert worker.get("/").location == "/login"
    login(worker, "updated@example.test", "new-temporary-password")
    assert worker.get("/admin").status_code == 200
    assert worker.get("/admin/users/2/remove").status_code == 403
    self_edit = "/admin/users/1/edit"
    assert (
        client.post(
            self_edit,
            data={
                **form,
                "name": "Admin",
                "email": "admin@example.test",
                "employee_code": "A1",
                "is_admin": "0",
                "pin": "",
            },
        ).location
        == "/admin"
    )
    assert client.get("/admin").status_code == 200

    worker.post("/punch/clock-in", data={"csrf_token": csrf(worker, "/")})
    assert b"Updated Worker" in client.get(remove).data
    removal_form = {"csrf_token": csrf(client, remove)}
    response = client.post(remove, data=removal_form, follow_redirects=True)
    assert b"Close the person" in response.data
    worker.post("/punch/clock-out", data={"csrf_token": csrf(worker, "/")})
    assert client.post(remove, data=removal_form).location == "/admin"
    assert client.get(remove).status_code == 404
    assert worker.get("/").location == "/login"
    assert b"Updated Worker" in client.get("/admin/export.csv").data
    assert b"Removed" in client.get("/admin").data
    kiosk = app.test_client()
    attempt = {
        "csrf_token": csrf(kiosk, "/kiosk"),
        "employee_code": "W2",
        "pin": "4321",
        "action": "clock-in",
    }
    assert b"was not recognized" in kiosk.post("/kiosk", data=attempt).data
    with closing(connect(app.config["DATABASE"])) as db:
        assert db.execute("SELECT is_active FROM users WHERE id=2").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM time_entries WHERE user_id=2").fetchone()[0] == 1
        assert (
            db.execute("SELECT COUNT(*) FROM audit_events WHERE action='user_removed'").fetchone()[
                0
            ]
            == 1
        )


def test_kiosk_off_hides_credentials_and_supports_web_only_accounts(app, client):
    app.config["KIOSK_ENABLED"] = False
    assert b"/kiosk" not in client.get("/login").data
    assert client.get("/kiosk").status_code == 404
    assert client.post("/kiosk").status_code == 404
    login(client, "admin@example.test", "long-test-password")
    for path in ("/admin", "/admin/users/2/edit", "/admin/reports"):
        body = client.get(path).data
        assert b"employee_code" not in body
        assert b"Kiosk PIN" not in body
    assert b"employee_code" not in client.get("/admin/export.csv").data
    assert b"employee_code" not in client.get("/admin/reports?format=csv").data
    assert client.get("/admin/reports?format=csv&columns=employee_code").status_code == 400
    form = {
        "csrf_token": csrf(client, "/admin"),
        "name": "Desk Worker",
        "email": "desk@example.test",
        "password": "desk-worker-password",
    }
    assert client.post("/admin/users", data=form).location == "/admin"
    assert (
        client.post("/admin/users/2/edit", data={**form, "email": "worker@example.test"}).location
        == "/admin"
    )
    with closing(connect(app.config["DATABASE"])) as db:
        desk_user = db.execute("SELECT * FROM users WHERE email='desk@example.test'").fetchone()
        original = db.execute("SELECT * FROM users WHERE id=2").fetchone()
        assert desk_user["pin_hash"] == ""
        assert original["employee_code"] == "W1"
        assert original["pin_hash"]
    desk = app.test_client()
    login(desk, "desk@example.test", "desk-worker-password")
    assert desk.post("/punch/clock-in", data={"csrf_token": csrf(desk, "/")}).location == "/"
    app.config["KIOSK_ENABLED"] = True
    edit = f"/admin/users/{desk_user['id']}/edit"
    assert desk_user["employee_code"].encode() not in client.get(edit).data
    kiosk_form = {**form, "employee_code": "DESK", "password": ""}
    assert b"4 to 12 digits" in client.post(edit, data=kiosk_form).data
    assert client.post(edit, data={**kiosk_form, "pin": "6789"}).location == "/admin"


def test_desk_only_bootstrap_needs_no_kiosk_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("PLAINPUNCH_KIOSK_ENABLED", "0")
    database = str(tmp_path / "desk.sqlite3")
    assert (
        main(
            [
                "--database",
                database,
                "create-admin",
                "--name",
                "Desk Admin",
                "--email",
                "desk-admin@example.test",
                "--password",
                "desk-admin-password",
            ]
        )
        == 0
    )
    with closing(connect(database)) as db:
        user = db.execute("SELECT * FROM users").fetchone()
        assert user["is_admin"] == 1
        assert user["pin_hash"] == ""
