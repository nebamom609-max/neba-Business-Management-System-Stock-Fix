import os, tempfile
_f = tempfile.NamedTemporaryFile(prefix="bms-v8-", suffix=".db", delete=False); _f.close()
os.environ.setdefault("SQLITE_PATH", _f.name)
os.environ["ALLOW_REGISTRATION"] = "1"
from app import app, db  # noqa: E402
app.config.update(TESTING=True)
PW = "strong-test-password-123"

def tok(c, path):
    c.get(path)
    with c.session_transaction() as s:
        return s["csrf"]

def owner(email):
    c = app.test_client()
    c.post("/register", data={"csrf": tok(c, "/register"), "name": "O", "email": email, "business": "B", "password": PW})
    c.post("/products", data={"csrf": tok(c, "/products"), "name": "P", "buy": "5", "sell": "10", "qty": "10"})
    return c

def one(sql, *a):
    with db() as c:
        return c.execute(sql, a).fetchone()

def pid(email):
    return one("SELECT p.id FROM products p JOIN users u ON u.id=p.user_id WHERE u.email=?", email)[0]

def test_weighted_average_cost():
    c = owner("wa@x.test"); p = pid("wa@x.test")
    c.post("/purchases", data={"csrf": tok(c, "/purchases"), "product_id": p, "qty": "10", "cost": "15", "paid": "0"})
    r = one("SELECT qty,buy FROM products WHERE id=?", p)
    assert r["qty"] == 20 and abs(r["buy"] - 10) < 1e-9   # (10*5 + 10*15) / 20

def test_credit_sale_can_be_paid_later_but_not_overpaid():
    c = owner("cr@x.test"); p = pid("cr@x.test")
    c.post("/sales", data={"csrf": tok(c, "/sales"), "product_id": p, "qty": "2", "paid": "5"})
    sid = one("SELECT id FROM sales WHERE product_id=?", p)[0]
    c.post(f"/sales/{sid}/pay", data={"csrf": tok(c, "/sales"), "amount": "100"})
    assert one("SELECT paid FROM sales WHERE id=?", sid)[0] == 5          # over-payment refused
    c.post(f"/sales/{sid}/pay", data={"csrf": tok(c, "/sales"), "amount": "15"})
    assert one("SELECT paid FROM sales WHERE id=?", sid)[0] == 20
    assert one("SELECT COUNT(*) FROM payments WHERE kind='sale' AND ref_id=?", sid)[0] == 1

def test_delete_sale_restores_stock():
    c = owner("del@x.test"); p = pid("del@x.test")
    c.post("/sales", data={"csrf": tok(c, "/sales"), "product_id": p, "qty": "4"})
    assert one("SELECT qty FROM products WHERE id=?", p)[0] == 6
    sid = one("SELECT id FROM sales WHERE product_id=?", p)[0]
    c.post(f"/sales/{sid}/delete", data={"csrf": tok(c, "/sales")})
    assert one("SELECT qty FROM products WHERE id=?", p)[0] == 10
    assert one("SELECT COUNT(*) FROM sales WHERE id=?", sid)[0] == 0

def test_staff_sale_is_attributed_and_staff_cannot_delete():
    c = owner("st@x.test"); p = pid("st@x.test")
    c.post("/staff", data={"csrf": tok(c, "/staff"), "action": "add", "name": "Sam", "email": "sam@x.test", "password": PW, "role": "sales"})
    s = app.test_client()
    s.post("/login", data={"csrf": tok(s, "/login"), "email": "sam@x.test", "password": PW})
    s.post("/sales", data={"csrf": tok(s, "/sales"), "product_id": p, "qty": "1"})
    row = one("SELECT s.id, u.name n FROM sales s JOIN users u ON u.id=s.created_by WHERE s.product_id=?", p)
    assert row["n"] == "Sam"
    assert s.post(f"/sales/{row['id']}/delete", data={"csrf": tok(s, "/sales")}).status_code == 403

def test_invalid_dates_rejected():
    c = owner("dt@x.test")
    c.post("/expenses", data={"csrf": tok(c, "/expenses"), "category": "x", "amount": "5", "created": "hello"})
    assert one("SELECT COUNT(*) FROM expenses WHERE category='x'")[0] == 0
    assert c.get("/dashboard?start=abc").status_code == 200

def test_security_headers_present():
    c = owner("sh@x.test"); r = c.get("/dashboard")
    assert r.headers["X-Frame-Options"] == "DENY" and "Content-Security-Policy" in r.headers


def test_super_admin_password_change_requires_16_characters():
    from werkzeug.security import generate_password_hash, check_password_hash
    email = "platform-admin@x.test"
    old_password = "old-super-admin-password"
    with db() as conn:
        conn.execute(
            "INSERT INTO users(name,email,password,business,role,owner_id,organization_id) VALUES(?,?,?,?,?,?,?)",
            ("Platform Admin", email, generate_password_hash(old_password), "Platform", "super_admin", None, None),
        )
    c = app.test_client()
    c.get("/login")
    with c.session_transaction() as sess:
        csrf = sess["csrf"]
    response = c.post("/login", data={"csrf": csrf, "email": email, "password": old_password})
    assert response.status_code == 302

    c.get("/password")
    with c.session_transaction() as sess:
        csrf = sess["csrf"]
    response = c.post("/password", data={"csrf": csrf, "old": old_password, "new": "123456789012345"})
    assert response.status_code == 302
    with db() as conn:
        stored = conn.execute("SELECT password FROM users WHERE email=?", (email,)).fetchone()["password"]
    assert check_password_hash(stored, old_password)

    c.get("/password")
    with c.session_transaction() as sess:
        csrf = sess["csrf"]
    new_password = "A-strong-admin-password-2026"
    response = c.post("/password", data={"csrf": csrf, "old": old_password, "new": new_password})
    assert response.status_code == 302
    with db() as conn:
        stored = conn.execute("SELECT password FROM users WHERE email=?", (email,)).fetchone()["password"]
    assert check_password_hash(stored, new_password)


def teardown_module():
    try: os.unlink(_f.name)
    except FileNotFoundError: pass

def test_bad_payment_input_without_referer_does_not_give_405():
    c = owner("pay405@x.test"); p = pid("pay405@x.test")
    c.post("/sales", data={"csrf": tok(c, "/sales"), "product_id": p, "qty": "1", "paid": "0"})
    sid = one("SELECT id FROM sales WHERE product_id=?", p)[0]
    r = c.post(f"/sales/{sid}/pay", data={"csrf": tok(c, "/sales"), "amount": "abc"}, follow_redirects=True)
    assert r.status_code == 200


def test_purchase_delete_is_blocked_to_protect_weighted_average_history():
    c = owner("purchase-lock@x.test"); p = pid("purchase-lock@x.test")
    c.post("/purchases", data={"csrf": tok(c, "/purchases"), "product_id": p, "qty": "2", "cost": "20", "paid": "0"})
    purchase_id = one("SELECT id FROM purchases WHERE product_id=? ORDER BY id DESC LIMIT 1", p)[0]
    before = one("SELECT qty,buy FROM products WHERE id=?", p)
    response = c.post(f"/purchases/{purchase_id}/delete", data={"csrf": tok(c, "/purchases")}, follow_redirects=True)
    assert response.status_code == 200
    after = one("SELECT qty,buy FROM products WHERE id=?", p)
    assert one("SELECT COUNT(*) FROM purchases WHERE id=?", purchase_id)[0] == 1
    assert after["qty"] == before["qty"] and after["buy"] == before["buy"]


def test_fractional_stock_has_no_float_drift():
    """0.3 stock allows exactly three sales of 0.1, then rejects a fourth."""
    c = owner("frac@x.test")
    c.post("/products", data={"csrf": tok(c, "/products"), "name": "Rice", "buy": "1", "sell": "2", "qty": "0.3"})
    p = one("SELECT id FROM products WHERE name='Rice' AND user_id=(SELECT id FROM users WHERE email=?)", "frac@x.test")[0]
    for _ in range(3):
        c.post("/sales", data={"csrf": tok(c, "/sales"), "product_id": p, "qty": "0.1", "paid": "0.2"})
    assert one("SELECT COUNT(*) FROM sales WHERE product_id=?", p)[0] == 3
    assert one("SELECT qty FROM products WHERE id=?", p)[0] == 0
    c.post("/sales", data={"csrf": tok(c, "/sales"), "product_id": p, "qty": "0.1", "paid": "0"})
    assert one("SELECT COUNT(*) FROM sales WHERE product_id=?", p)[0] == 3   # no stock left
    sid = one("SELECT id FROM sales WHERE product_id=? ORDER BY id LIMIT 1", p)[0]
    c.post(f"/sales/{sid}/delete", data={"csrf": tok(c, "/sales")})
    assert one("SELECT qty FROM products WHERE id=?", p)[0] == 0.1           # exact restore
