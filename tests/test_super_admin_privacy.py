import os
import tempfile
from werkzeug.security import generate_password_hash

_db = tempfile.NamedTemporaryFile(prefix="bms-superadmin-privacy-", suffix=".db", delete=False)
_db.close()
os.environ["SQLITE_PATH"] = _db.name
os.environ["ALLOW_REGISTRATION"] = "1"
from app import app, db  # noqa: E402
app.config.update(TESTING=True)


def test_super_admin_cannot_access_tenant_business_data_and_sees_only_account_metadata():
    with db() as conn:
        org_id = conn.execute(
            "INSERT INTO organizations(name,slug) VALUES(?,?)",
            ("Private Company Name", "private-company-test"),
        ).lastrowid
        owner_id = conn.execute(
            "INSERT INTO users(name,email,password,business,role,organization_id) VALUES(?,?,?,?,?,?)",
            ("Private Owner Name", "owner-privacy@example.test", generate_password_hash("owner-password-123"), "Private Company Name", "owner", org_id),
        ).lastrowid
        conn.execute(
            "INSERT INTO products(user_id,organization_id,name,buy,sell,qty,min_qty) VALUES(?,?,?,?,?,?,?)",
            (owner_id, org_id, "PRIVATE-COMPANY-PRODUCT", 5, 10, 7, 1),
        )
        conn.execute(
            "INSERT INTO users(name,email,password,business,role) VALUES(?,?,?,?,?)",
            ("Platform Admin", "platform-admin-privacy@example.test", generate_password_hash("Super-Admin-Test-Password-2026!"), "Platform", "super_admin"),
        )

    client = app.test_client()
    client.get("/login")
    with client.session_transaction() as sess:
        csrf = sess["csrf"]
    response = client.post("/login", data={
        "csrf": csrf,
        "email": "platform-admin-privacy@example.test",
        "password": "Super-Admin-Test-Password-2026!",
    })
    assert response.status_code == 302

    for path in ("/dashboard", "/products", "/sales", "/purchases", "/expenses", "/samples", "/losses", "/staff"):
        response = client.get(path)
        assert response.status_code == 403, path
        assert b"PRIVATE-COMPANY-PRODUCT" not in response.data

    response = client.get("/super-admin")
    assert response.status_code == 200
    assert b"Private Company Name" in response.data
    assert b"owner-privacy@example.test" in response.data
    assert b"active" in response.data
    assert b"Private Owner Name" not in response.data
    assert b"Users" not in response.data
    assert b"PRIVATE-COMPANY-PRODUCT" not in response.data


def test_login_rate_limit_is_persisted_in_database():
    from app import _login_rate_keys, _record_login_failure, _login_is_limited
    keys = _login_rate_keys("203.0.113.9", "nobody@example.test")
    now = 2_000_000_000.0
    for i in range(5):
        _record_login_failure(keys, now + i)
    assert _login_is_limited(keys, now + 6)
    with db() as conn:
        count = conn.execute("SELECT COUNT(*) FROM login_attempts WHERE key IN (?,?)", keys).fetchone()[0]
    assert count == 2


def teardown_module():
    try:
        os.unlink(_db.name)
    except FileNotFoundError:
        pass
