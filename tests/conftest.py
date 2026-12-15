"""Shared test setup.

Every test module imports the same `app` object, so Python only honours the
SQLITE_PATH of whichever module is imported first. Without this file, that
module's teardown deletes the database the other modules still use and the
combined run fails with "no such table". Creating one session-wide database
here, before any test module is imported, makes the full suite reliable.
"""
import os
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

_session_db = tempfile.NamedTemporaryFile(prefix="bms-session-", suffix=".db", delete=False)
_session_db.close()
os.environ["SQLITE_PATH"] = _session_db.name
os.environ["ALLOW_REGISTRATION"] = "1"
os.environ.pop("DATABASE_URL", None)

import app  # noqa: E402,F401  (creates schema once, before any test module runs)


def pytest_sessionfinish(session, exitstatus):
    try:
        os.unlink(_session_db.name)
    except OSError:
        pass
