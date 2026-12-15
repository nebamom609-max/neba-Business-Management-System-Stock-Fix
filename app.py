from flask import Flask, render_template, request, redirect, url_for, session, flash
from werkzeug.security import generate_password_hash, check_password_hash
import os, math, secrets, hashlib
import sqlite3
from db_layer import connect, USE_POSTGRES, IntegrityError
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from accounting import decimal_value, money as decimal_money, rate as decimal_rate, total as decimal_total, weighted_average, fmt_money, fmt_rate, migrate_sqlite_decimal_columns
import time
from functools import wraps
from urllib.parse import urlparse
from werkzeug.middleware.proxy_fix import ProxyFix

app = Flask(__name__)
if os.environ.get("TRUST_PROXY")=="1":  # set when running behind a reverse proxy / load balancer
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
def secret():
    if os.environ.get("SECRET_KEY"): return os.environ["SECRET_KEY"]
    f=os.path.join(os.path.dirname(os.path.abspath(__file__)),".secret_key")
    if not os.path.exists(f):
        with open(f,"w") as h: h.write(secrets.token_hex(32))
    with open(f) as h: return h.read()
if os.environ.get("APP_ENV") == "production" and not os.environ.get("SECRET_KEY"):
    raise RuntimeError("SECRET_KEY must be set in production.")
app.secret_key = secret()
app.jinja_env.filters["money"] = fmt_money
app.jinja_env.filters["rate"] = fmt_rate
app.config.update(SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SECURE=os.environ.get("HTTPS")=="1")
DB = os.environ.get("SQLITE_PATH", os.path.join(os.path.dirname(__file__), "business.db"))

def db():
    return connect(DB)

def init_db():
    if USE_POSTGRES:
        with db() as c:
            c.execute("SELECT pg_advisory_xact_lock(727274)")  # one worker creates tables at a time
            c.execute("""CREATE TABLE IF NOT EXISTS organizations (
                id BIGSERIAL PRIMARY KEY, name TEXT NOT NULL, slug TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','suspended')),
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
            c.execute("""CREATE TABLE IF NOT EXISTS users (
                id BIGSERIAL PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL, business TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'owner',
                owner_id BIGINT REFERENCES users(id), organization_id BIGINT REFERENCES organizations(id), UNIQUE(id, organization_id))""")
            c.execute("""CREATE TABLE IF NOT EXISTS products (
                id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id),
                organization_id BIGINT NOT NULL REFERENCES organizations(id), name TEXT NOT NULL,
                sku TEXT, buy DOUBLE PRECISION NOT NULL DEFAULT 0, sell DOUBLE PRECISION NOT NULL DEFAULT 0,
                qty DOUBLE PRECISION NOT NULL DEFAULT 0, min_qty DOUBLE PRECISION NOT NULL DEFAULT 0,
                UNIQUE(id, organization_id), FOREIGN KEY(user_id, organization_id) REFERENCES users(id, organization_id))""")
            c.execute("""CREATE TABLE IF NOT EXISTS customers (
                id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id),
                organization_id BIGINT NOT NULL REFERENCES organizations(id), name TEXT NOT NULL, phone TEXT, FOREIGN KEY(user_id, organization_id) REFERENCES users(id, organization_id))""")
            c.execute("""CREATE TABLE IF NOT EXISTS sales (
                id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id),
                organization_id BIGINT NOT NULL REFERENCES organizations(id), product_id BIGINT NOT NULL,
                customer TEXT, qty DOUBLE PRECISION NOT NULL CHECK(qty > 0),
                unit_price DOUBLE PRECISION NOT NULL CHECK(unit_price >= 0),
                unit_cost DOUBLE PRECISION NOT NULL CHECK(unit_cost >= 0), paid DOUBLE PRECISION NOT NULL DEFAULT 0 CHECK(paid >= 0),
                created TEXT NOT NULL, FOREIGN KEY(product_id, organization_id) REFERENCES products(id, organization_id), FOREIGN KEY(user_id, organization_id) REFERENCES users(id, organization_id))""")
            c.execute("""CREATE TABLE IF NOT EXISTS expenses (
                id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id),
                organization_id BIGINT NOT NULL REFERENCES organizations(id), category TEXT NOT NULL,
                description TEXT, amount DOUBLE PRECISION NOT NULL CHECK(amount >= 0), created TEXT NOT NULL, FOREIGN KEY(user_id, organization_id) REFERENCES users(id, organization_id))""")
            c.execute("""CREATE TABLE IF NOT EXISTS purchases (
                id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id),
                organization_id BIGINT NOT NULL REFERENCES organizations(id), product_id BIGINT NOT NULL,
                qty DOUBLE PRECISION NOT NULL CHECK(qty > 0), unit_cost DOUBLE PRECISION NOT NULL CHECK(unit_cost >= 0),
                paid DOUBLE PRECISION NOT NULL CHECK(paid >= 0), created TEXT NOT NULL,
                FOREIGN KEY(product_id, organization_id) REFERENCES products(id, organization_id), FOREIGN KEY(user_id, organization_id) REFERENCES users(id, organization_id))""")
            c.execute("""CREATE TABLE IF NOT EXISTS samples (
                id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id),
                organization_id BIGINT NOT NULL REFERENCES organizations(id), product_id BIGINT NOT NULL,
                recipient TEXT NOT NULL, phone TEXT, qty DOUBLE PRECISION NOT NULL CHECK(qty > 0),
                value DOUBLE PRECISION NOT NULL CHECK(value >= 0), created TEXT NOT NULL,
                FOREIGN KEY(product_id, organization_id) REFERENCES products(id, organization_id), FOREIGN KEY(user_id, organization_id) REFERENCES users(id, organization_id))""")
            c.execute("""CREATE TABLE IF NOT EXISTS losses (
                id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id),
                organization_id BIGINT NOT NULL REFERENCES organizations(id), product_id BIGINT,
                reason TEXT NOT NULL, qty DOUBLE PRECISION NOT NULL CHECK(qty >= 0),
                value DOUBLE PRECISION NOT NULL CHECK(value >= 0), created TEXT NOT NULL,
                FOREIGN KEY(product_id, organization_id) REFERENCES products(id, organization_id), FOREIGN KEY(user_id, organization_id) REFERENCES users(id, organization_id))""")
            c.execute("""CREATE TABLE IF NOT EXISTS payments (
                id BIGSERIAL PRIMARY KEY, organization_id BIGINT NOT NULL REFERENCES organizations(id),
                kind TEXT NOT NULL CHECK(kind IN ('sale','purchase')), ref_id BIGINT NOT NULL,
                amount DOUBLE PRECISION NOT NULL CHECK(amount > 0), created TEXT NOT NULL, created_by BIGINT)""")
            if not c.execute("SELECT 1 FROM information_schema.columns WHERE table_schema=current_schema() AND table_name='users' AND column_name='must_change'").fetchone():
                c.execute("ALTER TABLE users ADD COLUMN must_change INTEGER NOT NULL DEFAULT 0")
            c.execute("""CREATE TABLE IF NOT EXISTS admin_audit (
                id BIGSERIAL PRIMARY KEY, admin_id BIGINT, organization_id BIGINT,
                action TEXT NOT NULL, created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
            for table in ("sales", "expenses", "purchases", "samples", "losses"):
                if not c.execute("SELECT 1 FROM information_schema.columns WHERE table_schema=current_schema() AND table_name=? AND column_name='created_by'",(table,)).fetchone():
                    c.execute(f"ALTER TABLE {table} ADD COLUMN created_by BIGINT")
            c.execute("CREATE TABLE IF NOT EXISTS login_attempts (id BIGSERIAL PRIMARY KEY, key TEXT NOT NULL UNIQUE, attempts INTEGER NOT NULL, window_started DOUBLE PRECISION NOT NULL, locked_until DOUBLE PRECISION NOT NULL DEFAULT 0)")
            c.execute("CREATE INDEX IF NOT EXISTS ix_payments_ref ON payments(organization_id, kind, ref_id)")
            for table in ("users", "products", "customers", "sales", "expenses", "purchases", "samples", "losses"):
                c.execute(f"CREATE INDEX IF NOT EXISTS ix_{table}_organization ON {table}(organization_id)")
                if table not in ("users",):
                    c.execute(f"CREATE INDEX IF NOT EXISTS ix_{table}_user ON {table}(user_id)")
        return

    with db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript("""
        CREATE TABLE IF NOT EXISTS organizations(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,slug TEXT NOT NULL UNIQUE,status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','suspended')),created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,name TEXT NOT NULL,email TEXT UNIQUE NOT NULL,password TEXT NOT NULL,business TEXT NOT NULL,role TEXT NOT NULL DEFAULT 'owner',owner_id INTEGER,organization_id INTEGER REFERENCES organizations(id));
        CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,organization_id INTEGER,name TEXT NOT NULL,sku TEXT,buy REAL NOT NULL DEFAULT 0,sell REAL NOT NULL DEFAULT 0,qty REAL NOT NULL DEFAULT 0,min_qty REAL NOT NULL DEFAULT 0,FOREIGN KEY(user_id) REFERENCES users(id),FOREIGN KEY(organization_id) REFERENCES organizations(id));
        CREATE TABLE IF NOT EXISTS customers(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,organization_id INTEGER,name TEXT NOT NULL,phone TEXT,FOREIGN KEY(user_id) REFERENCES users(id),FOREIGN KEY(organization_id) REFERENCES organizations(id));
        CREATE TABLE IF NOT EXISTS sales(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,organization_id INTEGER,product_id INTEGER NOT NULL,customer TEXT,qty REAL NOT NULL,unit_price REAL NOT NULL,unit_cost REAL NOT NULL,paid REAL NOT NULL DEFAULT 0,created TEXT NOT NULL,FOREIGN KEY(user_id) REFERENCES users(id),FOREIGN KEY(organization_id) REFERENCES organizations(id),FOREIGN KEY(product_id) REFERENCES products(id));
        CREATE TABLE IF NOT EXISTS expenses(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,organization_id INTEGER,category TEXT NOT NULL,description TEXT,amount REAL NOT NULL,created TEXT NOT NULL,FOREIGN KEY(user_id) REFERENCES users(id),FOREIGN KEY(organization_id) REFERENCES organizations(id));
        CREATE TABLE IF NOT EXISTS purchases(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,organization_id INTEGER,product_id INTEGER NOT NULL,qty REAL NOT NULL,unit_cost REAL NOT NULL,paid REAL NOT NULL,created TEXT NOT NULL,FOREIGN KEY(user_id) REFERENCES users(id),FOREIGN KEY(organization_id) REFERENCES organizations(id),FOREIGN KEY(product_id) REFERENCES products(id));
        CREATE TABLE IF NOT EXISTS samples(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,organization_id INTEGER,product_id INTEGER NOT NULL,recipient TEXT NOT NULL,phone TEXT,qty REAL NOT NULL,value REAL NOT NULL,created TEXT NOT NULL,FOREIGN KEY(user_id) REFERENCES users(id),FOREIGN KEY(organization_id) REFERENCES organizations(id),FOREIGN KEY(product_id) REFERENCES products(id));
        CREATE TABLE IF NOT EXISTS losses(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,organization_id INTEGER,product_id INTEGER,reason TEXT NOT NULL,qty REAL NOT NULL,value REAL NOT NULL,created TEXT NOT NULL,FOREIGN KEY(user_id) REFERENCES users(id),FOREIGN KEY(organization_id) REFERENCES organizations(id),FOREIGN KEY(product_id) REFERENCES products(id));
        CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY AUTOINCREMENT,organization_id INTEGER NOT NULL,kind TEXT NOT NULL CHECK(kind IN ('sale','purchase')),ref_id INTEGER NOT NULL,amount REAL NOT NULL CHECK(amount>0),created TEXT NOT NULL,created_by INTEGER);
        CREATE TABLE IF NOT EXISTS admin_audit(id INTEGER PRIMARY KEY AUTOINCREMENT,admin_id INTEGER,organization_id INTEGER,action TEXT NOT NULL,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS login_attempts(id INTEGER PRIMARY KEY AUTOINCREMENT,key TEXT NOT NULL UNIQUE,attempts INTEGER NOT NULL,window_started REAL NOT NULL,locked_until REAL NOT NULL DEFAULT 0);
        """)
        for table in ("sales", "expenses", "purchases", "samples", "losses"):
            if "created_by" not in [r[1] for r in c.execute(f"PRAGMA table_info({table})")]:
                c.execute(f"ALTER TABLE {table} ADD COLUMN created_by INTEGER")
        for table in ("products", "customers", "sales", "expenses", "purchases", "samples", "losses"):
            cols=[r[1] for r in c.execute(f"PRAGMA table_info({table})")]
            if "organization_id" not in cols:
                c.execute(f"ALTER TABLE {table} ADD COLUMN organization_id INTEGER REFERENCES organizations(id)")
        cols=[r[1] for r in c.execute("PRAGMA table_info(users)")]
        if "role" not in cols: c.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'owner'")
        if "owner_id" not in cols: c.execute("ALTER TABLE users ADD COLUMN owner_id INTEGER")
        if "organization_id" not in cols: c.execute("ALTER TABLE users ADD COLUMN organization_id INTEGER REFERENCES organizations(id)")
        if "must_change" not in cols: c.execute("ALTER TABLE users ADD COLUMN must_change INTEGER NOT NULL DEFAULT 0")
        owners=c.execute("SELECT id,business FROM users WHERE owner_id IS NULL AND role='owner' AND organization_id IS NULL").fetchall()
        for owner in owners:
            base=''.join(ch.lower() if ch.isalnum() else '-' for ch in (owner['business'] or 'company')).strip('-') or 'company'
            slug=f"{base}-{owner['id']}"
            oid=c.execute("INSERT INTO organizations(name,slug) VALUES(?,?)",(owner['business'] or 'Business',slug)).lastrowid
            c.execute("UPDATE users SET organization_id=? WHERE id=? OR owner_id=?",(oid,owner['id'],owner['id']))
        # Backfill tenant identifiers for existing V5/V6 records.
        for table in ("products", "customers", "sales", "expenses", "purchases", "samples", "losses"):
            c.execute(f"UPDATE {table} SET organization_id=(SELECT organization_id FROM users WHERE users.id={table}.user_id) WHERE organization_id IS NULL")
        for table in ("users", "products", "customers", "sales", "expenses", "purchases", "samples", "losses"):
            c.execute(f"CREATE INDEX IF NOT EXISTS ix_{table}_organization ON {table}(organization_id)")

def migrate_decimal_columns():
    """Add exact-decimal shadow columns and migrate legacy REAL/DOUBLE values once.

    Legacy columns remain for backward compatibility, but application accounting
    reads and writes only the *_decimal columns after this migration.
    """
    mapping = {
        "products": {"buy_decimal": ("buy", 4), "sell_decimal": ("sell", 2)},
        "sales": {"unit_price_decimal": ("unit_price", 2), "unit_cost_decimal": ("unit_cost", 4), "paid_decimal": ("paid", 2)},
        "expenses": {"amount_decimal": ("amount", 2)},
        "purchases": {"unit_cost_decimal": ("unit_cost", 4), "paid_decimal": ("paid", 2)},
        "samples": {"value_decimal": ("value", 2)},
        "losses": {"value_decimal": ("value", 2)},
        "payments": {"amount_decimal": ("amount", 2)},
    }
    with db() as c:
        for table, columns in mapping.items():
            if USE_POSTGRES:
                existing = {r[0] for r in c.execute("SELECT column_name FROM information_schema.columns WHERE table_schema=current_schema() AND table_name=?", (table,)).fetchall()}
            else:
                existing = {r[1] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
            if not USE_POSTGRES:
                migrate_sqlite_decimal_columns(c, {table: columns})
                continue
            for new_col, (old_col, places) in columns.items():
                if new_col in existing:
                    continue
                c.execute(f"ALTER TABLE {table} ADD COLUMN {new_col} NUMERIC(28,8) NOT NULL DEFAULT 0")
                c.execute(f"UPDATE {table} SET {new_col}=ROUND(COALESCE({old_col},0)::numeric,{places})")

init_db()
migrate_decimal_columns()

ACCESS={"accountant":{"dashboard","products","sales","purchases","expenses","losses","pay_sale","pay_purchase"},"sales":{"products","sales","pay_sale"}}
WRITE={"accountant":{"purchases","expenses","losses","pay_sale","pay_purchase"},"sales":{"sales","pay_sale"}}

@app.before_request
def csrf():
    session.setdefault("csrf",secrets.token_hex(16))
    if request.method=="POST" and request.form.get("csrf")!=session["csrf"]: return "Invalid form token. Reload the page.",400

@app.after_request
def security_headers(r):
    r.headers.setdefault("X-Frame-Options","DENY")
    r.headers.setdefault("X-Content-Type-Options","nosniff")
    r.headers.setdefault("Referrer-Policy","same-origin")
    r.headers.setdefault("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
    if request.endpoint!="static": r.headers.setdefault("Cache-Control","no-store")
    if os.environ.get("HTTPS")=="1": r.headers.setdefault("Strict-Transport-Security","max-age=31536000")
    return r

def back():
    """Return to the page the form came from (same host only)."""
    ref=urlparse(request.referrer or "")
    if ref.netloc==request.host and ref.path: return ref.path+("?"+ref.query if ref.query else "")
    rule=request.url_rule
    return request.path if rule and "GET" in rule.methods else url_for("index")

@app.errorhandler(ValueError)
def bad_value(e):
    flash("ያስገቡት ቁጥር ወይም ቀን ትክክል አይደለም።","error"); return redirect(back())

def num(name,default=None):
    raw=request.form.get(name) or default
    v=float(raw if raw is not None else "x")
    if not math.isfinite(v) or v<0 or v>1e12: raise ValueError(name)
    return round(v,3)  # quantities use at most 3 decimals

def mon(name,default=None):
    """Parse currency input as Decimal and round half-up to cents."""
    raw=request.form.get(name)
    if raw is None or raw == "":
        if default is None: raise ValueError(name)
        raw=default
    value=decimal_money(raw)
    if value > Decimal("1000000000000"): raise ValueError(name)
    return value

def dt(name):
    """Date input: empty means today; anything that is not a real YYYY-MM-DD date is rejected."""
    raw=(request.form.get(name) or "").strip()
    if not raw: return str(date.today())
    return date.fromisoformat(raw).isoformat()

def admin_password_problem(pw):
    """Super Admin passwords: 20+ characters with lower, upper, digit and symbol."""
    if len(pw)<20: return "Super Admin password ቢያንስ 20 ፊደል ይሁን።"
    if not (any(c.islower() for c in pw) and any(c.isupper() for c in pw) and any(c.isdigit() for c in pw) and any(not c.isalnum() for c in pw)):
        return "Password ትንሽ ፊደል፣ ትልቅ ፊደል፣ ቁጥርና ምልክት ማካተት አለበት።"
    return None

def audit(c,action,org_id):
    c.execute("INSERT INTO admin_audit(admin_id,organization_id,action) VALUES(?,?,?)",(session.get("me"),org_id,action))

def login_required(fn):
    @wraps(fn)
    def inner(*a,**kw):
        with db() as c: me=c.execute("SELECT * FROM users WHERE id=?",(session.get("me"),)).fetchone()
        if not me or session.get("key")!=me["password"][-16:]:
            session.clear(); return redirect(url_for("login"))
        # Platform Super Admin is deliberately denied access to every tenant
        # business-data route. Organization management lives on separate routes.
        if me["role"]=="super_admin":
            return "Access denied: platform administrators cannot access company business data.", 403
        if me["organization_id"]!=session.get("organization_id"):
            session.clear(); return redirect(url_for("login"))
        if me["must_change"]:
            flash("መጀመሪያ የራስዎን አዲስ password ያስገቡ።","error"); return redirect(url_for("password"))
        role=session.get("role","owner")
        with db() as c:
            org=c.execute("SELECT status FROM organizations WHERE id=?",(session.get("organization_id"),)).fetchone()
        if not org or org["status"]!="active":
            session.clear(); flash("የድርጅቱ መለያ አይሰራም።","error"); return redirect(url_for("login"))
        if role!="owner":
            page=request.endpoint
            if page=="dashboard" and role=="sales": return redirect(url_for("sales"))
            if page not in ACCESS[role] or (request.method=="POST" and page not in WRITE[role]): return "ፈቃድ የለዎትም (not allowed)",403
        return fn(*a,**kw)
    return inner

@app.route("/healthz")
def healthz():
    try:
        with db() as c:
            c.execute("SELECT 1").fetchone()
        return {"status": "ok", "database": "connected"}, 200
    except Exception:
        app.logger.exception("Health check failed")
        return {"status": "error", "database": "unavailable"}, 503

@app.route("/")
def index():
    if session.get("role")=="super_admin": return redirect(url_for("super_admin"))
    return redirect(url_for("dashboard") if "uid" in session else url_for("login"))

@app.route("/register", methods=["GET","POST"])
def register():
    if os.environ.get("ALLOW_REGISTRATION")!="1":
        flash("ምዝገባ ዝግ ነው። አስተዳዳሪውን ያነጋግሩ።","error"); return redirect(url_for("login"))
    if request.method=="POST":
        name=request.form.get("name","").strip(); email=request.form.get("email","").strip().lower()
        pw=request.form.get("password",""); business=request.form.get("business","").strip()
        if not name or not email or not business or len(pw)<8:
            flash("ስም፣ Email፣ የድርጅት ስም ያስገቡ፤ Password ቢያንስ 8 ፊደል ይሁን።","error")
        else:
            try:
                with db() as c:
                    cur=c.execute("INSERT INTO users(name,email,password,business,role) VALUES(?,?,?,?,?)",(name,email,generate_password_hash(pw),business,"owner"))
                    owner_id=cur.lastrowid
                    base=''.join(ch.lower() if ch.isalnum() else '-' for ch in business).strip('-') or 'company'
                    slug=f"{base[:40]}-{secrets.token_hex(3)}"
                    org=c.execute("INSERT INTO organizations(name,slug) VALUES(?,?)",(business,slug)).lastrowid
                    c.execute("UPDATE users SET organization_id=? WHERE id=?",(org,owner_id))
                    user=c.execute("SELECT password FROM users WHERE id=?",(owner_id,)).fetchone()
                session.clear(); session["uid"]=session["me"]=owner_id; session["key"]=user["password"][-16:]; session["business"]=business; session["role"]="owner"; session["organization_id"]=org
                return redirect(url_for("dashboard"))
            except IntegrityError: flash("ይህ Email ቀድሞ ተመዝግቧል።","error")
    return render_template("auth.html", mode="register")

def _login_rate_keys(remote_addr, email):
    """Opaque per-IP and per-IP+email keys; no raw email/IP is stored."""
    ip = remote_addr or "unknown"
    return (
        hashlib.sha256(("ip:" + ip).encode("utf-8")).hexdigest(),
        hashlib.sha256(("account:" + ip + ":" + email).encode("utf-8")).hexdigest(),
    )

def _login_is_limited(keys, now):
    with db() as c:
        for key in keys:
            row=c.execute("SELECT attempts,window_started,locked_until FROM login_attempts WHERE key=?",(key,)).fetchone()
            if row and (row["locked_until"] > now or (now-row["window_started"] < 900 and row["attempts"] >= 5)):
                return True
    return False

def _record_login_failure(keys, now):
    with db() as c:
        for key in keys:
            row=c.execute("SELECT attempts,window_started FROM login_attempts WHERE key=?",(key,)).fetchone()
            if row and now-row["window_started"] < 900:
                attempts=row["attempts"]+1; started=row["window_started"]
            else:
                attempts=1; started=now
            locked=now+900 if attempts>=5 else 0
            c.execute("INSERT INTO login_attempts(key,attempts,window_started,locked_until) VALUES(?,?,?,?) ON CONFLICT(key) DO UPDATE SET attempts=excluded.attempts,window_started=excluded.window_started,locked_until=excluded.locked_until",(key,attempts,started,locked))

def _clear_account_login_failures(account_key):
    with db() as c:
        c.execute("DELETE FROM login_attempts WHERE key=?",(account_key,))

@app.route("/login", methods=["GET","POST"])
def login():
    if request.method=="POST":
        email=request.form.get("email", "").strip().lower()
        password=request.form.get("password", "")
        keys=_login_rate_keys(request.remote_addr,email)
        if _login_is_limited(keys,time.time()):
            flash("ብዙ የመግቢያ ሙከራ ተደርጓል። ከ15 ደቂቃ በኋላ ይሞክሩ።","error"); return render_template("auth.html",mode="login"),429
        with db() as c: u=c.execute("SELECT * FROM users WHERE email=?",(email,)).fetchone()
        if u and check_password_hash(u["password"],password):
            _clear_account_login_failures(keys[1]); session.clear(); session["me"]=u["id"]; session["key"]=u["password"][-16:]; session["role"]=u["role"]
            if u["role"]=="super_admin": return redirect(url_for("super_admin"))
            owner_id=u["owner_id"] or u["id"]
            with db() as c:
                org=c.execute("SELECT id,name,status FROM organizations WHERE id=?",(u["organization_id"],)).fetchone()
            if not org or org["status"]!="active":
                session.clear(); flash("የድርጅቱ መለያ በአስተዳዳሪ ታግዷል።","error"); return redirect(url_for("login"))
            session["uid"]=owner_id; session["organization_id"]=org["id"]; session["business"]=org["name"]; return redirect(url_for("dashboard"))
        _record_login_failure(keys,time.time())
        flash("Email ወይም Password ትክክል አይደለም።","error")
    return render_template("auth.html",mode="login")

@app.route("/logout",methods=["POST"])
def logout(): session.clear(); return redirect(url_for("login"))

@app.route("/dashboard")
@login_required
def dashboard():
    uid=session["uid"]
    def _d(n,default):
        raw=request.args.get(n,"").strip()
        if not raw: return default
        try: return date.fromisoformat(raw).isoformat()
        except ValueError: flash("ቀኑ ትክክል አይደለም።","error"); return default
    start=_d("start","0000-01-01"); end=_d("end","9999-12-31"); org=session["organization_id"]
    with db() as c:
        sales_rows=c.execute("SELECT qty,unit_price_decimal,unit_cost_decimal,paid_decimal,created FROM sales WHERE user_id=? AND organization_id=? AND created BETWEEN ? AND ?",(uid,org,start,end)).fetchall()
        all_sales_rows=c.execute("SELECT qty,unit_price_decimal,paid_decimal FROM sales WHERE user_id=? AND organization_id=?",(uid,org)).fetchall()
        expense_rows=c.execute("SELECT amount_decimal FROM expenses WHERE user_id=? AND organization_id=? AND created BETWEEN ? AND ?",(uid,org,start,end)).fetchall()
        sample_rows=c.execute("SELECT value_decimal FROM samples WHERE user_id=? AND organization_id=? AND created BETWEEN ? AND ?",(uid,org,start,end)).fetchall()
        loss_rows=c.execute("SELECT value_decimal FROM losses WHERE user_id=? AND organization_id=? AND created BETWEEN ? AND ?",(uid,org,start,end)).fetchall()
        purchase_rows=c.execute("SELECT qty,unit_cost_decimal,paid_decimal FROM purchases WHERE user_id=? AND organization_id=?",(uid,org)).fetchall()
        products=c.execute("SELECT * FROM products WHERE user_id=? AND organization_id=? ORDER BY name",(uid,org)).fetchall()
        last_reset=c.execute("SELECT created_at FROM admin_audit WHERE organization_id=? AND action='owner_password_reset' ORDER BY id DESC LIMIT 1",(org,)).fetchone()
        recent_rows=c.execute("SELECT s.*,p.name product,u.name seller FROM sales s JOIN products p ON p.id=s.product_id AND p.organization_id=s.organization_id LEFT JOIN users u ON u.id=s.created_by WHERE s.user_id=? AND s.organization_id=? ORDER BY s.id DESC LIMIT 6",(uid,org)).fetchall()
    revenue=sum((decimal_total(r["qty"],r["unit_price_decimal"]) for r in sales_rows),Decimal("0.00"))
    cogs=sum((decimal_total(r["qty"],r["unit_cost_decimal"]) for r in sales_rows),Decimal("0.00"))
    expenses=sum((decimal_money(r["amount_decimal"]) for r in expense_rows),Decimal("0.00"))
    samples=sum((decimal_money(r["value_decimal"]) for r in sample_rows),Decimal("0.00"))
    losses=sum((decimal_money(r["value_decimal"]) for r in loss_rows),Decimal("0.00"))
    stock=sum((decimal_total(p["qty"],p["buy_decimal"]) for p in products),Decimal("0.00"))
    receivable=sum((max(Decimal("0.00"),decimal_total(r["qty"],r["unit_price_decimal"])-decimal_money(r["paid_decimal"])) for r in all_sales_rows),Decimal("0.00"))
    payable=sum((max(Decimal("0.00"),decimal_total(r["qty"],r["unit_cost_decimal"])-decimal_money(r["paid_decimal"])) for r in purchase_rows),Decimal("0.00"))
    gross=revenue-cogs; net=gross-expenses-samples-losses
    alerts=[]
    for p in products:
        if p["qty"]<=p["min_qty"]: alerts.append(f'{p["name"]}: የStock መጠን ዝቅተኛ ነው ({p["qty"]:g})')
    if net<0: alerts.append("ወጪዎችና ኪሳራዎች ከጠቅላላ ትርፍ በላይ ናቸው፤ ወጪዎችን ይመርምሩ።")
    recent=[]
    for row in recent_rows:
        item=dict(row); item["total_decimal"]=decimal_total(item["qty"],item["unit_price_decimal"]); recent.append(item)
    return render_template("dashboard.html", revenue=revenue,cogs=cogs,expenses=expenses,gross=gross,net=net,stock=stock,receivable=receivable,payable=payable,last_reset=(last_reset[0] if last_reset and session.get("role","owner")=="owner" else None),alerts=alerts,recent=recent,samples=samples,losses=losses)

@app.route("/products",methods=["GET","POST"])
@login_required
def products():
    uid=session["uid"]
    if request.method=="POST":
        with db() as c: c.execute("INSERT INTO products(user_id,organization_id,name,sku,buy,sell,qty,min_qty,buy_decimal,sell_decimal) VALUES(?,?,?,?,?,?,?,?,?,?)",(uid,session["organization_id"],request.form["name"],request.form.get("sku"),float(mon("buy")),float(mon("sell")),num("qty"),num("min_qty",0),format(decimal_rate(request.form.get("buy")),"f"),format(decimal_money(request.form.get("sell")),"f")))
        flash("ዕቃው ተመዝግቧል።","success"); return redirect(url_for("products"))
    q=request.args.get("q","").strip()
    with db() as c: rows=c.execute("SELECT * FROM products WHERE user_id=? AND organization_id=? AND (lower(name) LIKE '%%' || lower(?) || '%%' OR lower(COALESCE(sku,'')) LIKE '%%' || lower(?) || '%%' OR ?='') ORDER BY id DESC",(uid,session["organization_id"],q,q,q)).fetchall()
    return render_template("products.html",products=rows)

@app.route("/products/<int:pid>",methods=["GET","POST"])
@login_required
def edit_product(pid):
    uid=session["uid"]
    if session.get("role","owner")!="owner": return "not allowed",403
    with db() as c:
        p=c.execute("SELECT * FROM products WHERE id=? AND user_id=? AND organization_id=?",(pid,uid,session["organization_id"])).fetchone()
        if not p: return "not found",404
        if request.method=="POST":
            if request.form.get("action")=="delete":
                used=any(c.execute(f"SELECT 1 FROM {t} WHERE product_id=? AND organization_id=?",(pid,session["organization_id"])).fetchone() for t in ("sales","purchases","samples","losses"))
                if used: flash("ታሪክ ያለው ዕቃ ሊሰረዝ አይችልም።","error")
                else: c.execute("DELETE FROM products WHERE id=? AND organization_id=?",(pid,session["organization_id"])); flash("ዕቃው ተሰርዟል።","success")
            else:
                name=request.form["name"].strip()
                if not name: raise ValueError("name")
                buy=decimal_rate(request.form.get("buy")); sell=decimal_money(request.form.get("sell"))
                c.execute("UPDATE products SET name=?,sku=?,buy=?,sell=?,buy_decimal=?,sell_decimal=?,qty=?,min_qty=? WHERE id=? AND organization_id=?",(name,request.form.get("sku"),float(buy),float(sell),format(buy,"f"),format(sell,"f"),num("qty"),num("min_qty",0),pid,session["organization_id"])); flash("ተቀይሯል።","success")
            return redirect(url_for("products"))
    return render_template("edit_product.html",p=p)

PAGE=100
def paging():
    try: page=max(1,int(request.args.get("page","1")))
    except ValueError: page=1
    return page,(page-1)*PAGE

def money_ok(paid,amount): return decimal_money(paid) <= decimal_money(amount)

@app.route("/sales",methods=["GET","POST"])
@login_required
def sales():
    uid=session["uid"]; org=session["organization_id"]
    if request.method=="POST":
        pid=int(request.form["product_id"]); qty=num("qty"); paid=mon("paid",0); created=dt("created")
        with db() as c:
            p=c.execute("SELECT * FROM products WHERE id=? AND user_id=? AND organization_id=?",(pid,uid,org)).fetchone()
            if not p or qty<=0 or round(qty,3)>round(p["qty"],3): flash("የዕቃ ብዛት ወይም Stock ትክክል አይደለም።","error")
            else:
                price=decimal_money(request.form.get("price") or p["sell_decimal"]) if session.get("role","owner")=="owner" else decimal_money(p["sell_decimal"])
                sale_total=decimal_total(qty,price)
                if not money_ok(paid,sale_total): raise ValueError("paid")
                if not c.execute("UPDATE products SET qty=ROUND(CAST(qty AS NUMERIC)-?,3) WHERE id=? AND organization_id=? AND ROUND(CAST(qty AS NUMERIC),3)>=?",(qty,pid,org,qty)).rowcount: raise ValueError("stock")
                c.execute("INSERT INTO sales(user_id,created_by,organization_id,product_id,customer,qty,unit_price,unit_cost,paid,created,unit_price_decimal,unit_cost_decimal,paid_decimal) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",(uid,session["me"],org,pid,request.form.get("customer"),qty,float(price),float(decimal_rate(p["buy_decimal"])),float(paid),created,format(price,"f"),format(decimal_rate(p["buy_decimal"]),"f"),format(paid,"f")))
                flash("ሽያጩ ተመዝግቧል።","success")
        return redirect(url_for("sales"))
    page,off=paging()
    with db() as c:
        ps=c.execute("SELECT * FROM products WHERE user_id=? AND organization_id=? ORDER BY name",(uid,org)).fetchall()
        rows=c.execute("SELECT s.*,p.name product,u.name seller FROM sales s JOIN products p ON p.id=s.product_id AND p.organization_id=s.organization_id LEFT JOIN users u ON u.id=s.created_by WHERE s.user_id=? AND s.organization_id=? ORDER BY s.id DESC LIMIT ? OFFSET ?",(uid,org,PAGE+1,off)).fetchall()
    sales_view=[]
    for row in rows[:PAGE]:
        item=dict(row); item["total_decimal"]=decimal_total(item["qty"],item["unit_price_decimal"]); item["due_decimal"]=max(Decimal("0.00"),item["total_decimal"]-decimal_money(item["paid_decimal"])); sales_view.append(item)
    return render_template("sales.html",products=ps,sales=sales_view,page=page,has_next=len(rows)>PAGE,today=str(date.today()))

def _pay(kind,rid,table,dest):
    """Record a later payment using exact Decimal currency arithmetic."""
    uid=session["uid"]; org=session["organization_id"]; amt=mon("amount"); created=dt("created")
    if amt<=0: raise ValueError("amount")
    unit_col="unit_price_decimal" if kind=="sale" else "unit_cost_decimal"
    paid_col="paid_decimal"
    with db() as c:
        row=c.execute(f"SELECT qty,{unit_col},{paid_col} FROM {table} WHERE id=? AND user_id=? AND organization_id=?",(rid,uid,org)).fetchone()
        if not row: return "not found",404
        due=max(Decimal("0.00"),decimal_total(row["qty"],row[unit_col])-decimal_money(row[paid_col]))
        if amt>due:
            flash("መጠኑ ከቀረው ዕዳ በላይ ነው።","error")
        else:
            new_paid=decimal_money(row[paid_col])+amt
            c.execute(f"UPDATE {table} SET {paid_col}=?,paid=? WHERE id=? AND organization_id=?",(format(new_paid,"f"),float(new_paid),rid,org))
            c.execute("INSERT INTO payments(organization_id,kind,ref_id,amount,created,created_by,amount_decimal) VALUES(?,?,?,?,?,?,?)",(org,kind,rid,float(amt),created,session["me"],format(amt,"f")))
            flash("ክፍያው ተመዝግቧል።","success")
    return redirect(url_for(dest))

@app.route("/sales/<int:sid>/pay",methods=["POST"])
@login_required
def pay_sale(sid): return _pay("sale",sid,"sales","sales")

@app.route("/purchases/<int:pid>/pay",methods=["POST"])
@login_required
def pay_purchase(pid): return _pay("purchase",pid,"purchases","purchases")

@app.route("/<any(sales,purchases,expenses,samples,losses):kind>/<int:rid>/delete",methods=["POST"])
@login_required
def delete_record(kind,rid):
    """Owner-only deletion; purchases are immutable until stock-cost ledgering exists."""
    if session.get("role","owner")!="owner": return "not allowed",403
    if kind=="purchases":
        flash("የግዢ መዝገብ መሰረዝ ለጊዜው ተዘግቷል፤ የStock ዋጋ ታሪክ እንዳይበላሽ የግዢ ማስተካከያ መዝገብ ያስፈልጋል።","error")
        return redirect(url_for("purchases"))
    uid=session["uid"]; org=session["organization_id"]
    with db() as c:
        r=c.execute(f"SELECT * FROM {kind} WHERE id=? AND user_id=? AND organization_id=?",(rid,uid,org)).fetchone()
        if not r: return "not found",404
        pid=r["product_id"] if "product_id" in r.keys() else None
        if kind in ("sales","samples","losses") and pid and r["qty"]>0:
            c.execute("UPDATE products SET qty=ROUND(CAST(qty AS NUMERIC)+?,3) WHERE id=? AND organization_id=?",(r["qty"],pid,org))
        elif kind=="purchases":
            if not c.execute("UPDATE products SET qty=ROUND(CAST(qty AS NUMERIC)-?,3) WHERE id=? AND organization_id=? AND ROUND(CAST(qty AS NUMERIC),3)>=?",(r["qty"],pid,org,r["qty"])).rowcount:
                flash("ከዚህ ግዢ የገባው Stock ተሸጧል፤ መሰረዝ አይቻልም።","error"); return redirect(url_for(kind))
        if kind in ("sales","purchases"):
            c.execute("DELETE FROM payments WHERE kind=? AND ref_id=? AND organization_id=?",("sale" if kind=="sales" else "purchase",rid,org))
        c.execute(f"DELETE FROM {kind} WHERE id=? AND organization_id=?",(rid,org))
        flash("ተሰርዟል።","success")
    return redirect(url_for(kind))

@app.route("/expenses",methods=["GET","POST"])
@login_required
def expenses():
    uid=session["uid"]; org=session["organization_id"]
    if request.method=="POST":
        amount=mon("amount"); created=dt("created")
        with db() as c: c.execute("INSERT INTO expenses(user_id,created_by,organization_id,category,description,amount,created,amount_decimal) VALUES(?,?,?,?,?,?,?,?)",(uid,session["me"],org,request.form["category"],request.form.get("description"),float(amount),created,format(amount,"f")))
        flash("ወጪው ተመዝግቧል።","success"); return redirect(url_for("expenses"))
    page,off=paging()
    with db() as c: rows=c.execute("SELECT * FROM expenses WHERE user_id=? AND organization_id=? ORDER BY id DESC LIMIT ? OFFSET ?",(uid,org,PAGE+1,off)).fetchall()
    return render_template("expenses.html",expenses=rows[:PAGE],page=page,has_next=len(rows)>PAGE,today=str(date.today()))

@app.route("/purchases",methods=["GET","POST"])
@login_required
def purchases():
    uid=session["uid"]; org=session["organization_id"]
    if request.method=="POST":
        pid=int(request.form["product_id"]); qty=num("qty"); cost=mon("cost"); paid=mon("paid",0); created=dt("created")
        with db() as c:
            p=c.execute("SELECT * FROM products WHERE id=? AND user_id=? AND organization_id=?",(pid,uid,org)).fetchone()
            if not p or qty<=0: flash("መረጃው ትክክል አይደለም።","error")
            else:
                old=max(p["qty"],0)
                old_buy=decimal_rate(p["buy_decimal"]); cost=decimal_rate(cost)
                purchase_total=decimal_total(qty,cost)
                if not money_ok(paid,purchase_total): raise ValueError("paid")
                new_buy=weighted_average(old,old_buy,qty,cost)
                c.execute("INSERT INTO purchases(user_id,created_by,organization_id,product_id,qty,unit_cost,paid,created,unit_cost_decimal,paid_decimal) VALUES(?,?,?,?,?,?,?,?,?,?)",(uid,session["me"],org,pid,qty,float(cost),float(paid),created,format(cost,"f"),format(paid,"f")))
                c.execute("UPDATE products SET qty=ROUND(CAST(qty AS NUMERIC)+?,3),buy=?,buy_decimal=? WHERE id=? AND organization_id=?",(qty,float(new_buy),format(new_buy,"f"),pid,org)); flash("ግዢው ተመዝግቧል።","success")
        return redirect(url_for("purchases"))
    page,off=paging()
    with db() as c:
        ps=c.execute("SELECT * FROM products WHERE user_id=? AND organization_id=? ORDER BY name",(uid,org)).fetchall()
        rows=c.execute("SELECT b.*,p.name product,u.name buyer FROM purchases b JOIN products p ON p.id=b.product_id AND p.organization_id=b.organization_id LEFT JOIN users u ON u.id=b.created_by WHERE b.user_id=? AND b.organization_id=? ORDER BY b.id DESC LIMIT ? OFFSET ?",(uid,org,PAGE+1,off)).fetchall()
    purchase_view=[]
    for row in rows[:PAGE]:
        item=dict(row); item["total_decimal"]=decimal_total(item["qty"],item["unit_cost_decimal"]); item["due_decimal"]=max(Decimal("0.00"),item["total_decimal"]-decimal_money(item["paid_decimal"])); purchase_view.append(item)
    return render_template("purchases.html",products=ps,purchases=purchase_view,page=page,has_next=len(rows)>PAGE,today=str(date.today()))

@app.route("/samples",methods=["GET","POST"])
@login_required
def samples():
    uid=session["uid"]; org=session["organization_id"]
    if request.method=="POST":
        pid=int(request.form["product_id"]); qty=num("qty"); created=dt("created")
        with db() as c:
            p=c.execute("SELECT * FROM products WHERE id=? AND user_id=? AND organization_id=?",(pid,uid,org)).fetchone()
            if not p or qty<=0 or round(qty,3)>round(p["qty"],3): flash("Stock የለም ወይም ብዛት ትክክል አይደለም።","error")
            else:
                if not c.execute("UPDATE products SET qty=ROUND(CAST(qty AS NUMERIC)-?,3) WHERE id=? AND organization_id=? AND ROUND(CAST(qty AS NUMERIC),3)>=?",(qty,pid,org,qty)).rowcount: raise ValueError("stock")
                c.execute("INSERT INTO samples(user_id,created_by,organization_id,product_id,recipient,phone,qty,value,created,value_decimal) VALUES(?,?,?,?,?,?,?,?,?,?)",(uid,session["me"],org,pid,request.form["recipient"],request.form.get("phone"),qty,float(decimal_total(qty,p["buy_decimal"])),created,format(decimal_total(qty,p["buy_decimal"]),"f")))
                flash("Sample ተመዝግቧል።","success")
        return redirect(url_for("samples"))
    page,off=paging()
    with db() as c:
        ps=c.execute("SELECT * FROM products WHERE user_id=? AND organization_id=?",(uid,org)).fetchall()
        rows=c.execute("SELECT s.*,p.name product FROM samples s JOIN products p ON p.id=s.product_id AND p.organization_id=s.organization_id WHERE s.user_id=? AND s.organization_id=? ORDER BY s.id DESC LIMIT ? OFFSET ?",(uid,org,PAGE+1,off)).fetchall()
    return render_template("samples.html",products=ps,samples=rows[:PAGE],page=page,has_next=len(rows)>PAGE,today=str(date.today()))

@app.route("/losses",methods=["GET","POST"])
@login_required
def losses():
    uid=session["uid"]; org=session["organization_id"]
    if request.method=="POST":
        pid=int(request.form["product_id"]) if request.form.get("product_id") else None
        qty=num("qty",0); value=mon("value",0); created=dt("created")
        with db() as c:
            if pid and not c.execute("SELECT 1 FROM products WHERE id=? AND user_id=? AND organization_id=?",(pid,uid,org)).fetchone():
                flash("መረጃው ትክክል አይደለም።","error"); return redirect(url_for("losses"))
            if pid and qty>0 and not c.execute("UPDATE products SET qty=ROUND(CAST(qty AS NUMERIC)-?,3) WHERE id=? AND organization_id=? AND ROUND(CAST(qty AS NUMERIC),3)>=?",(qty,pid,org,qty)).rowcount:
                flash("Stock የለም።","error"); return redirect(url_for("losses"))
            c.execute("INSERT INTO losses(user_id,created_by,organization_id,product_id,reason,qty,value,created,value_decimal) VALUES(?,?,?,?,?,?,?,?,?)",(uid,session["me"],org,pid,request.form["reason"],qty,float(value),created,format(value,"f")))
            flash("ኪሳራው ተመዝግቧል።","success")
        return redirect(url_for("losses"))
    page,off=paging()
    with db() as c:
        ps=c.execute("SELECT * FROM products WHERE user_id=? AND organization_id=?",(uid,org)).fetchall()
        rows=c.execute("SELECT l.*,p.name product FROM losses l LEFT JOIN products p ON p.id=l.product_id AND p.user_id=l.user_id AND p.organization_id=l.organization_id WHERE l.user_id=? AND l.organization_id=? ORDER BY l.id DESC LIMIT ? OFFSET ?",(uid,org,PAGE+1,off)).fetchall()
    return render_template("losses.html",products=ps,losses=rows[:PAGE],page=page,has_next=len(rows)>PAGE,today=str(date.today()))

@app.route("/staff",methods=["GET","POST"])
@login_required
def staff():
    uid=session["uid"]
    if request.method=="POST":
        f=request.form; action=f.get("action"); pw=f.get("password","")
        with db() as c:
            if action=="delete":
                c.execute("DELETE FROM users WHERE id=? AND owner_id=? AND organization_id=?",(f.get("id"),uid,session["organization_id"])); flash("ሠራተኛው ተሰርዟል።","success")
            elif len(pw)<8: flash("Password ቢያንስ 8 ፊደል መሆን አለበት።","error")
            elif action=="reset":
                c.execute("UPDATE users SET password=? WHERE id=? AND owner_id=? AND organization_id=?",(generate_password_hash(pw),f.get("id"),uid,session["organization_id"])); flash("Password ተቀይሯል።","success")
            else:
                name=f.get("name","").strip(); email=f.get("email","").strip().lower(); role=f.get("role")
                if not name or not email or role not in ("accountant","sales"): flash("መረጃው ትክክል አይደለም።","error")
                else:
                    try:
                        c.execute("INSERT INTO users(name,email,password,business,role,owner_id,organization_id) VALUES(?,?,?,?,?,?,?)",(name,email,generate_password_hash(pw),session["business"],role,uid,session["organization_id"])); flash("ሠራተኛው ተጨምሯል።","success")
                    except IntegrityError: flash("ይህ Email ቀድሞ ተመዝግቧል።","error")
        return redirect(url_for("staff"))
    with db() as c: rows=c.execute("SELECT * FROM users WHERE owner_id=? AND organization_id=? ORDER BY name",(uid,session["organization_id"])).fetchall()
    return render_template("staff.html",staff=rows)


def super_admin_required(fn):
    @wraps(fn)
    def inner(*a,**kw):
        with db() as c: me=c.execute("SELECT * FROM users WHERE id=?",(session.get("me"),)).fetchone()
        if not me or me["role"]!="super_admin" or session.get("key")!=me["password"][-16:]:
            session.clear(); return redirect(url_for("login"))
        return fn(*a,**kw)
    return inner

@app.route("/password",methods=["GET","POST"])
def password():
    with db() as c: me=c.execute("SELECT * FROM users WHERE id=?",(session.get("me"),)).fetchone()
    if not me or session.get("key")!=me["password"][-16:]:
        session.clear(); return redirect(url_for("login"))
    if request.method=="POST":
        new=request.form.get("new",""); least=16 if me["role"]=="super_admin" else 8
        if not check_password_hash(me["password"],request.form.get("old","")): flash("የአሁኑ password ትክክል አይደለም።","error")
        elif len(new)<least: flash(f"Password ቢያንስ {least} ፊደል ይሁን።","error")
        elif me["role"]=="super_admin" and admin_password_problem(new): flash(admin_password_problem(new),"error")
        elif new==request.form.get("old",""): flash("አዲሱ password ከአሁኑ የተለየ መሆን አለበት።","error")
        else:
            hashed=generate_password_hash(new)
            with db() as c: c.execute("UPDATE users SET password=?,must_change=0 WHERE id=?",(hashed,me["id"]))
            session["key"]=hashed[-16:]; flash("Password ተቀይሯል።","success")
        return redirect(url_for("password"))
    return render_template("password.html",min_length=20 if me["role"]=="super_admin" else 8)

@app.route("/super-admin/organizations/<int:oid>/password",methods=["POST"])
@super_admin_required
def super_admin_reset(oid):
    pw=request.form.get("password","")
    if len(pw)<16: flash("Password ቢያንስ 16 ፊደል ይሁን።","error")
    else:
        with db() as c:
            if not c.execute("UPDATE users SET password=?,must_change=1 WHERE organization_id=? AND role='owner'",(generate_password_hash(pw),oid)).rowcount:
                flash("ድርጅቱ አልተገኘም።","error"); return redirect(url_for("super_admin"))
            audit(c,"owner_password_reset",oid)
        flash("ጊዜያዊ password ተቀምጧል፤ ባለቤቱ በመጀመሪያ መግቢያ ይቀይረዋል።","success")
    return redirect(url_for("super_admin"))

@app.route("/super-admin",methods=["GET"])
@super_admin_required
def super_admin():
    with db() as c:
        orgs=c.execute("SELECT o.id,o.name,o.status,o.created_at,(SELECT u.email FROM users u WHERE u.organization_id=o.id AND u.role='owner' ORDER BY u.id LIMIT 1) AS owner_email FROM organizations o ORDER BY o.id DESC").fetchall()
    return render_template("super_admin.html",organizations=orgs)

@app.route("/super-admin/organizations",methods=["POST"])
@super_admin_required
def super_admin_create_org():
    f=request.form; name=f.get("business","").strip(); owner=f.get("name","").strip(); email=f.get("email","").strip().lower(); pw=f.get("password","")
    if not all((name,owner,email)) or len(pw)<16:
        flash("ሁሉንም መረጃ ያስገቡ፤ Password ቢያንስ 16 ፊደል ይሁን።","error"); return redirect(url_for("super_admin"))
    try:
        with db() as c:
            uid=c.execute("INSERT INTO users(name,email,password,business,role,must_change) VALUES(?,?,?,?, 'owner',1)",(owner,email,generate_password_hash(pw),name)).lastrowid
            base=''.join(ch.lower() if ch.isalnum() else '-' for ch in name).strip('-') or 'company'
            slug=f"{base[:40]}-{secrets.token_hex(3)}"
            oid=c.execute("INSERT INTO organizations(name,slug) VALUES(?,?)",(name,slug)).lastrowid
            c.execute("UPDATE users SET organization_id=? WHERE id=?",(oid,uid))
            audit(c,"organization_created",oid)
        flash("ድርጅቱ በተሳካ ሁኔታ ተፈጥሯል።","success")
    except IntegrityError: flash("ይህ Email ቀድሞ ተመዝግቧል።","error")
    return redirect(url_for("super_admin"))

@app.route("/super-admin/organizations/<int:oid>/status",methods=["POST"])
@super_admin_required
def super_admin_org_status(oid):
    status=request.form.get("status")
    if status not in ("active","suspended"): return "Invalid status",400
    with db() as c:
        changed=c.execute("UPDATE organizations SET status=? WHERE id=?",(status,oid)).rowcount
        if not changed: return "Organization not found",404
        audit(c,"organization_"+status,oid)
    flash("የድርጅቱ ሁኔታ ተቀይሯል።","success")
    return redirect(url_for("super_admin"))

if __name__=="__main__":
    try:
        from waitress import serve
        serve(app,host="127.0.0.1",port=5000,threads=8)
    except ImportError: app.run(host="127.0.0.1",port=5000,debug=False)
