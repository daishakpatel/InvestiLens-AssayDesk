"""The DCF model, its reverse and the sensitivity grid (§37.6, ADR-0080)."""

from __future__ import annotations

from decimal import Decimal

from app.finance.dcf import Assumptions, grid, implied_growth, value

D = Decimal
# A flat $10 of free cash flow a year (revenue 100, margin 10%), discounted at 10% forever, is
# worth exactly $100: the five explicit years plus the terminal value must add up to that.
FLAT = Assumptions(growth=D(0), fcf_margin=D("0.1"), discount_rate=D("0.1"), terminal_growth=D(0))


def test_a_flat_perpetuity_is_worth_cash_flow_over_rate() -> None:
    v = value(D(100), D(0), D(1), FLAT)
    assert [y.free_cash_flow for y in v.years] == [D(10)] * 5
    assert v.terminal_value == D(100)
    assert v.enterprise_value.quantize(D("0.0001")) == D(100)


def test_net_cash_and_shares_move_value_per_share() -> None:
    v = value(D(100), D(20), D(4), FLAT)  # (100 + 20) / 4 shares
    assert v.value_per_share.quantize(D("0.0001")) == D(30)


def test_growth_compounds_revenue_and_lifts_value() -> None:
    grown = value(D(100), D(0), D(1), Assumptions(D("0.1"), D("0.1"), D("0.1"), D(0)))
    assert grown.years[1].revenue == D("121.00")  # 100 x 1.1^2
    assert grown.value_per_share > value(D(100), D(0), D(1), FLAT).value_per_share


def test_reverse_dcf_finds_the_growth_the_price_implies() -> None:
    assert implied_growth(D(100), D(0), D(1), D(100), FLAT) == D(0)
    g = implied_growth(D(100), D(0), D(1), D(150), FLAT)
    assert g is not None and g > 0
    at_g = Assumptions(g, FLAT.fcf_margin, FLAT.discount_rate, FLAT.terminal_growth)
    assert abs(value(D(100), D(0), D(1), at_g).value_per_share - D(150)) < D("0.05")


def test_reverse_dcf_declines_what_it_cannot_solve() -> None:
    negative = Assumptions(D(0), D("-0.05"), D("0.1"), D(0))
    assert implied_growth(D(100), D(0), D(1), D(100), negative) is None  # value falls with growth
    assert implied_growth(D(100), D(0), D(1), D(10**9), FLAT) is None  # beyond +100% a year


def test_grid_centres_on_the_chosen_case_and_blanks_impossible_cells() -> None:
    g = grid(D(100), D(0), D(1), FLAT, ("discount_rate", D("0.05")), ("terminal_growth", D("0.05")))
    assert g.row_values == [D("0.00"), D("0.05"), D("0.1"), D("0.15"), D("0.20")]
    assert g.col_values == [D("-0.10"), D("-0.05"), D(0), D("0.05"), D("0.10")]
    assert g.values[2][2] == D("100.00")  # the chosen case
    assert g.values[0][2] is None  # discount 0% <= terminal 0%
    assert g.values[1][4] is None  # discount 5% <= terminal 10%
    assert g.values[3][2] is not None and g.values[3][2] < D(100)  # a higher rate, a lower value
