import os
import tempfile

# Give this test process its own SQLite database before importing the Flask app.
_DB_FILE = tempfile.NamedTemporaryFile(prefix="bms-test-", suffix=".db", delete=False)
_DB_FILE.close()
os.environ["SQLITE_PATH"] = _DB_FILE.name

os.environ["ALLOW_REGISTRATION"] = "1"
from app import app, db  # noqa: E402

app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)


def _token(client, path):
    client.get(path)
    with client.session_transaction() as sess:
        return sess["csrf"]


def _register(client, owner, email, business):
    token = _token(client, "/register")
    response = client.post("/register", data={
        "csrf": token, "name": owner, "email": email,
        "business": business, "password": "strong-test-password-123",
    }, follow_redirects=True)
    assert response.status_code == 200


def test_two_organizations_cannot_see_each_others_products():
    first = app.test_client()
    second = app.test_client()
    _register(first, "Owner One", "owner-one@example.test", "Company One")
    token = _token(first, "/products")
    response = first.post("/products", data={
        "csrf": token, "name": "SECRET-PRODUCT-ONE", "sku": "ONE-1",
        "buy": "5", "sell": "10", "qty": "3", "min_qty": "0",
    }, follow_redirects=True)
    assert response.status_code == 200

    _register(second, "Owner Two", "owner-two@example.test", "Company Two")
    response = second.get("/products")
    assert response.status_code == 200
    assert b"SECRET-PRODUCT-ONE" not in response.data
    with db() as conn:
        product_id = conn.execute("SELECT id FROM products WHERE name=?", ("SECRET-PRODUCT-ONE",)).fetchone()[0]
    assert second.get(f"/products/{product_id}").status_code == 404

    response = first.get("/products")
    assert b"SECRET-PRODUCT-ONE" in response.data


def teardown_module():
    try:
        os.unlink(_DB_FILE.name)
    except FileNotFoundError:
        pass
