import os, tempfile
from werkzeug.security import generate_password_hash
_f = tempfile.NamedTemporaryFile(prefix="bms-adm-", suffix=".db", delete=False); _f.close()
os.environ["SQLITE_PATH"] = _f.name
from app import app, db, admin_password_problem  # noqa: E402
app.config.update(TESTING=True)
ADMIN_PW = "Platform-Admin-Pass-2026!"

def tok(c, p):
    c.get(p)
    with c.session_transaction() as s: return s["csrf"]

def login(email, pw):
    c = app.test_client()
    r = c.post("/login", data={"csrf": tok(c, "/login"), "email": email, "password": pw})
    assert r.status_code == 302
    return c

def setup_admin():
    with db() as conn:
        if not conn.execute("SELECT 1 FROM users WHERE email='adm@x.test'").fetchone():
            conn.execute("INSERT INTO users(name,email,password,business,role) VALUES(?,?,?,?,?)",
                         ("Adm", "adm@x.test", generate_password_hash(ADMIN_PW), "Platform", "super_admin"))

def test_orphan_cross_tenant_template_removed():
    assert not os.path.exists(os.path.join(os.path.dirname(__file__), "..", "templates", "super_admin_org_data.html"))

def test_admin_password_rule():
    assert admin_password_problem("short")
    assert admin_password_problem("alllowercaseandlongenough")
    assert admin_password_problem(ADMIN_PW) is None

def test_owner_must_change_admin_set_password_and_reset_is_visible():
    setup_admin(); adm = login("adm@x.test", ADMIN_PW)
    adm.post("/super-admin/organizations", data={"csrf": tok(adm, "/super-admin"), "business": "Acme", "name": "Own", "email": "own@x.test", "password": "temporary-password-123"})
    owner = login("own@x.test", "temporary-password-123")
    r = owner.get("/dashboard"); assert r.status_code == 302 and "/password" in r.headers["Location"]
    assert owner.get("/products").status_code == 302                      # blocked until changed
    owner.post("/password", data={"csrf": tok(owner, "/password"), "old": "temporary-password-123", "new": "temporary-password-123"})
    assert owner.get("/dashboard").status_code == 302                      # same password refused
    owner.post("/password", data={"csrf": tok(owner, "/password"), "old": "temporary-password-123", "new": "owners-own-secret-1"})
    assert owner.get("/dashboard").status_code == 200
    with db() as c: oid = c.execute("SELECT organization_id FROM users WHERE email='own@x.test'").fetchone()[0]
    adm.post(f"/super-admin/organizations/{oid}/password", data={"csrf": tok(adm, "/super-admin"), "password": "another-temp-password-9"})
    c2 = app.test_client()
    assert c2.post("/login", data={"csrf": tok(c2, "/login"), "email": "own@x.test", "password": "owners-own-secret-1"}).status_code == 200  # old password dead
    again = login("own@x.test", "another-temp-password-9")
    assert again.get("/dashboard").status_code == 302                      # forced to change again
    again.post("/password", data={"csrf": tok(again, "/password"), "old": "another-temp-password-9", "new": "owners-second-secret-2"})
    page = again.get("/dashboard").get_data(as_text=True)
    assert "ያስጀመረው" in page                                             # owner is warned
    with db() as c:
        acts = [r[0] for r in c.execute("SELECT action FROM admin_audit WHERE organization_id=? ORDER BY id", (oid,))]
    assert acts == ["organization_created", "owner_password_reset"]

def teardown_module():
    try: os.unlink(_f.name)
    except FileNotFoundError: pass
