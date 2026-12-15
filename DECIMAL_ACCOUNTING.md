# Decimal Accounting (V8.3)

## What changed

- All currency input is parsed with Python `Decimal`, not binary `float`.
- Currency totals are rounded to two decimal places using `ROUND_HALF_UP`.
- Unit purchase cost and weighted-average inventory cost retain four decimal places.
- Sales, COGS, customer receivables, supplier payables, expenses, samples, losses, payments, and inventory valuation are calculated in Python with `Decimal`.
- SQL `SUM(qty * money_column)` and SQL floating-point payment accumulation have been removed from the accounting paths.
- Dedicated exact columns (`*_decimal`) are used for accounting. SQLite stores canonical decimal strings in `TEXT`; PostgreSQL stores exact `NUMERIC(28,8)` values.
- Legacy REAL/DOUBLE columns are retained and mirrored for compatibility with existing reports and integrations. The application does not use them for financial calculations.

## Existing database migration

On application startup, a one-time additive migration creates the exact columns and copies legacy values using decimal string conversion (SQLite) or rounded NUMERIC conversion (PostgreSQL). Existing columns and rows are not dropped. The migration only runs for columns that do not already exist.

**Before deploying to a production database, take a database backup.** Verify the converted balances and stock valuation after migration.

## Precision policy

- Currency amounts / sale prices / paid amounts: 2 decimal places.
- Unit purchase cost and weighted-average unit cost: 4 decimal places.
- Extended line totals: multiply quantity by exact decimal unit rate, then round half-up to 2 currency decimals.

## Tests

Run:

```bash
pip install -r requirements.txt
pip install -r requirements-dev.txt
pytest -q
```

The Decimal helper and SQLite migration tests are in `tests/test_decimal_accounting.py`.
