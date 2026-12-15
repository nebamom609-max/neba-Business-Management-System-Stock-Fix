# V8.3 Decimal Accounting Test Report

## Passed in this build environment

- Decimal unit and rounding tests: **7 passed**.
- Decimal schema contract tests: **3 passed**.
- Combined runnable tests: **10 passed**.
- Python bytecode compilation: **passed** for all 12 Python files.
- Python AST parsing: **passed** for all 12 Python files.

## Full suite (SQLite)

- Full pytest run including Flask integration, tenant isolation, admin boundary, privacy and decimal tests: **26 passed**.
- Regression test added for fractional stock (0.3 stock = exactly three sales of 0.1; previously float drift blocked the third sale).

## Not run here

- PostgreSQL integration tests were **not** run (SQLite only). Stock updates use `ROUND(CAST(qty AS NUMERIC),3)`, which is valid on both databases, but verify on a PostgreSQL copy before launch.

Run the suite yourself:

```bash
python -m pip install -r requirements.txt -r requirements-dev.txt
pytest -q
```

## Important deployment note

Take a database backup before first deployment. The startup migration adds exact decimal columns and retains the legacy numeric columns and existing records. After migration, verify balances, inventory valuation, receivables, and payables before using the system for live bookkeeping.
- Jinja template compilation: **passed** for all 14 HTML templates (with the application's `money` and `rate` filters registered).
