from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")


def test_financial_routes_use_decimal_shadow_columns():
    required = (
        "buy_decimal", "sell_decimal", "unit_price_decimal", "unit_cost_decimal",
        "paid_decimal", "amount_decimal", "value_decimal",
    )
    for column in required:
        assert column in APP


def test_financial_aggregates_are_not_sql_float_expressions():
    assert "SUM(qty*unit_price)" not in APP
    assert "SUM(qty*unit_cost)" not in APP
    assert "paid=paid+?" not in APP


def test_developer_contact_is_in_footer():
    footer = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
    assert "neba moh" in footer
    assert "0942146300" in footer
    assert "https://t.me/N432nn" in footer
