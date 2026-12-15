"""Exact decimal arithmetic helpers for the Business Management System.

Money is persisted in dedicated DECIMAL/TEXT columns, never calculated with
binary floating-point. Currency totals are rounded half-up to two decimals;
unit costs retain four decimal places for weighted-average inventory costing.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

CENT = Decimal("0.01")
RATE = Decimal("0.0001")
ZERO = Decimal("0.00")
MAX_MONEY = Decimal("1000000000000")


def decimal_value(value, default="0"):
    if value is None or value == "":
        value = default
    try:
        result = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("invalid decimal")
    if not result.is_finite() or abs(result) > MAX_MONEY:
        raise ValueError("decimal out of range")
    return result


def money(value):
    value = decimal_value(value)
    if value < 0:
        raise ValueError("money cannot be negative")
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def rate(value):
    value = decimal_value(value)
    if value < 0:
        raise ValueError("rate cannot be negative")
    return value.quantize(RATE, rounding=ROUND_HALF_UP)


def total(qty, unit_rate):
    return (decimal_value(qty) * decimal_value(unit_rate)).quantize(CENT, rounding=ROUND_HALF_UP)


def weighted_average(old_qty, old_rate, new_qty, new_rate):
    old_q = decimal_value(old_qty)
    new_q = decimal_value(new_qty)
    denominator = old_q + new_q
    if denominator <= 0:
        return rate(0)
    numerator = old_q * rate(old_rate) + new_q * rate(new_rate)
    return (numerator / denominator).quantize(RATE, rounding=ROUND_HALF_UP)


def fmt_money(value):
    amount = decimal_value(value).quantize(CENT, rounding=ROUND_HALF_UP)
    return f"{amount:,.2f}"


def legacy_decimal(value, places=4):
    """Convert an existing REAL/DOUBLE value through its decimal string form."""
    quantum = RATE if places == 4 else CENT
    return decimal_value(value).quantize(quantum, rounding=ROUND_HALF_UP)


def migrate_sqlite_decimal_columns(connection, mapping):
    """Add TEXT decimal columns and backfill legacy numeric values once.

    `mapping` maps table -> {new_column: (legacy_column, decimal_places)}.
    The supplied connection must be in a transaction-capable context.
    """
    for table, columns in mapping.items():
        existing = {row[1] for row in connection.execute(f"PRAGMA table_info({table})").fetchall()}
        for new_col, (old_col, places) in columns.items():
            if new_col in existing:
                continue
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {new_col} TEXT NOT NULL DEFAULT '0'")
            rows = connection.execute(f"SELECT id,{old_col} FROM {table}").fetchall()
            for row in rows:
                value = legacy_decimal(row[1], places)
                connection.execute(f"UPDATE {table} SET {new_col}=? WHERE id=?", (format(value, "f"), row[0]))
            existing.add(new_col)


def fmt_rate(value):
    return f"{rate(value):,.4f}"
