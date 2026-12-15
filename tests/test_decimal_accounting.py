from decimal import Decimal
from accounting import money, rate, total, weighted_average, fmt_money


def test_currency_rounds_half_up_not_binary_float():
    assert money("1.005") == Decimal("1.01")
    assert money("2.675") == Decimal("2.68")


def test_decimal_totals_do_not_accumulate_float_drift():
    result = sum((total("0.1", "0.10") for _ in range(1000)), Decimal("0.00"))
    assert result == Decimal("10.00")


def test_weighted_average_retains_four_decimal_places():
    result = weighted_average("10", "1.0000", "3", "1.3333")
    assert result == Decimal("1.0769")


def test_large_decimal_values_are_exact():
    assert total("123456.789", "9876.54") == Decimal("1219325914.83")


def test_money_formatting():
    assert fmt_money("1234567.8") == "1,234,567.80"
    assert fmt_money("-12.345") == "-12.35"


def test_negative_and_non_finite_money_rejected():
    for value in ("-1", "NaN", "Infinity", "1e99"):
        try:
            money(value)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted invalid money: {value}")


def test_sqlite_legacy_migration_is_exact_and_idempotent():
    import sqlite3
    from accounting import migrate_sqlite_decimal_columns
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE products(id INTEGER PRIMARY KEY, buy REAL NOT NULL, sell REAL NOT NULL)")
    conn.execute("INSERT INTO products(id,buy,sell) VALUES(1,2.675,3.125)")
    mapping = {"products": {"buy_decimal": ("buy", 2), "sell_decimal": ("sell", 2)}}
    migrate_sqlite_decimal_columns(conn, mapping)
    row = conn.execute("SELECT buy_decimal,sell_decimal FROM products WHERE id=1").fetchone()
    assert row == ("2.68", "3.13")
    conn.execute("UPDATE products SET buy_decimal='9.99' WHERE id=1")
    migrate_sqlite_decimal_columns(conn, mapping)
    assert conn.execute("SELECT buy_decimal FROM products WHERE id=1").fetchone()[0] == "9.99"
    conn.close()
