"""Create the first platform Super Admin or securely reset an existing one.

Run this command in the same environment and against the same database as the app:
    python create_super_admin.py
No default credentials are shipped or printed.
"""
import getpass

from werkzeug.security import generate_password_hash
from db_layer import IntegrityError
from app import db, admin_password_problem


def main():
    print("Super Admin account setup / password reset")
    email = input("Super Admin email: ").strip().lower()
    if not email or "@" not in email or len(email) > 254:
        raise SystemExit("A valid email address is required.")

    password = getpass.getpass("New password (minimum 20 characters; use upper/lowercase, digits and symbols): ")
    confirm = getpass.getpass("Confirm new password: ")
    problem = admin_password_problem(password)
    if problem:
        raise SystemExit(problem)
    if password != confirm:
        raise SystemExit("Passwords do not match.")

    hashed = generate_password_hash(password)
    try:
        with db() as conn:
            existing = conn.execute(
                "SELECT id, role FROM users WHERE lower(email)=?", (email,)
            ).fetchone()
            if existing:
                if existing["role"] != "super_admin":
                    raise SystemExit(
                        "This email belongs to a non-Super Admin account. "
                        "Use a different email; no account was changed."
                    )
                conn.execute(
                    "UPDATE users SET password=? WHERE id=?",
                    (hashed, existing["id"]),
                )
                action = "reset"
            else:
                name = input("Super Admin name: ").strip()
                if not name:
                    raise SystemExit("Name is required.")
                conn.execute(
                    "INSERT INTO users(name,email,password,business,role,owner_id,organization_id) "
                    "VALUES(?,?,?,'Platform','super_admin',NULL,NULL)",
                    (name, email, hashed),
                )
                action = "created"
    except IntegrityError:
        raise SystemExit("The email address is already registered.")

    print(f"Super Admin account {action}. Sign in at /login.")
    print("For a password reset, sign out of all active sessions and sign in again.")


if __name__ == "__main__":
    main()
