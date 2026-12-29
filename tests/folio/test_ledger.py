"""Check economic behavior against independent examples with no host or provider."""

from datetime import timedelta
from decimal import ROUND_UP, Inexact, InvalidOperation, localcontext
from decimal import Decimal as D

import pytest

from finance_research_agent.folio.ledger import apply, fund
from finance_research_agent.folio.models import Buy, Sell, Settle, Watch

from .synthetic import FRIDAY, TUESDAY, command, lifecycle, profile, quote


def run(policy, *actions):
    row = fund(policy)
    for n, action in enumerate(actions, 1):
        request = command(f"step-{n}", row.state.version, action)
        row = apply(policy, row.state, request, recorded_at=request.effective_at)
    return row


BUY = lifecycle()[0].action
REDUCE = lifecycle()[1].action


@pytest.mark.parametrize(
    ("bid", "expected_price"), [("95", "95"), ("94.50", "94.50"), ("82.01", "82.01")]
)
def test_stop_supersedes_simultaneous_reduction_and_charges_once(bid, expected_price):
    row = run(profile(), BUY, Sell(quote=quote(2, bid, "96"), quantity=4))
    assert (row.kind, row.reason) == ("STOP", "SUPERSEDED_BY_STOP")
    assert (row.fill.price, row.fill.quantity, row.fill.fee) == (D(expected_price), 10, 1)
    assert (row.state.shares, row.state.cost, row.state.stop) == (0, 0, None)
    assert row.state.unsettled == D(expected_price) * 10 - 1


def test_stop_only_protects_remainder_and_never_sells_flat():
    above = Watch(quote=quote(3, "95.01", "95.02"))
    row = run(profile(), BUY, REDUCE, above)
    assert (row.kind, row.fill, row.state.shares, row.state.stop) == ("MARK", None, 6, 95)
    touch = Watch(quote=quote(4, "95", "95.01"))
    row = run(profile(), BUY, REDUCE, above, touch)
    assert (row.kind, row.fill.quantity, row.state.unsettled) == ("STOP", 6, 976)
    assert [lot.source_id for lot in row.state.lots] == ["step-2", "step-4"]
    again = run(profile(), BUY, REDUCE, above, touch, Watch(quote=quote(5, "90", "91")))
    assert (again.kind, again.fill, again.state.equity) == ("MARK", None, 1975)


def test_weighted_cost_with_purchase_and_sale_fees_s01():
    policy = profile(capital=D(5000), max_exposure=D(5000), max_stop_risk=D(700))
    extra = Buy(quote=quote(2, "119", "120"), quantity=10, stop=D("95"))
    before = run(policy, BUY, extra).state
    assert (before.shares, before.cost, before.stop) == (20, 2202, 95)
    row = run(policy, BUY, extra, Sell(quote=quote(3, "130", "131"), quantity=10))
    assert (row.state.unsettled, row.state.realized, row.state.cost) == (1299, 198, 1101)


def test_residual_cent_is_kept_until_the_last_sale_s02():
    policy = profile(fee=D("0"), max_stop_risk=D(500))
    purchase = Buy(quote=quote(1, "33", "33.33333333"), quantity=3, stop=D(30))
    sales = [Sell(quote=quote(i, "35", "36"), quantity=1) for i in (2, 3, 4)]
    states = [run(policy, purchase, *sales[:n]).state for n in range(4)]
    assert [s.cost for s in states] == [100, D("66.67"), D("33.33"), 0]
    assert (states[-1].realized, states[-1].shares, states[-1].stop) == (5, 0, None)


def test_unsettled_proceeds_cannot_fund_purchase_s03():
    policy = profile(capital=D(500), fee=D(0))
    purchase = Buy(quote=quote(), quantity=4, stop=D(90))
    sale = Sell(quote=quote(2, "125", "126"), quantity=4)
    rebuy = Buy(quote=quote(3), quantity=2, stop=D(90))
    row = run(policy, purchase, sale, rebuy)
    assert (row.kind, row.reason, row.fill) == ("REJECTED", "CASH_LIMIT", None)
    assert (row.state.settled, row.state.unsettled, row.state.shares) == (100, 500, 0)
    assert row.state == run(policy, purchase, sale).state


def test_settlement_uses_frozen_calendar_and_cannot_be_double_counted():
    p = profile()
    sold = run(p, BUY, REDUCE).state
    for days in (0, 1, 2, 3):
        at = FRIDAY + timedelta(days=days, hours=2)
        early = apply(
            p, sold, command("early", 3, Settle(through_sequence=2), at=at), recorded_at=at
        )
        assert early.reason == "NOT_DUE" and early.state == sold
    late = TUESDAY + timedelta(minutes=1)
    ticket = Buy(quote=quote(3, at=late), quantity=1, stop=D(95))
    before = apply(p, sold, command("buy", 3, ticket), recorded_at=late)
    assert before.reason == "SETTLEMENT_REQUIRED" and before.state == sold
    paid = apply(p, sold, lifecycle()[2], recorded_at=TUESDAY)
    assert paid.state.equity == sold.equity
    assert paid.released == sold.lots
    retry = apply(
        p, paid.state, command("again", 4, Settle(through_sequence=2), at=late), recorded_at=late
    )
    assert retry.reason == "NOT_DUE" and retry.state == paid.state
    bought = apply(p, paid.state, command("buy2", 4, ticket), recorded_at=late)
    assert (bought.state.settled, bought.state.shares) == (1305, 7)


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"capital": D("1000.99")}, "CASH_LIMIT"),
        ({"max_exposure": D("999.99")}, "EXPOSURE_LIMIT"),
        ({"max_stop_risk": D("50.99")}, "RISK_LIMIT"),
        ({"settlement_dates": (FRIDAY.date(),)}, "CALENDAR_UNAVAILABLE"),
        ({"settlement_dates": (TUESDAY.date(),)}, "CALENDAR_UNAVAILABLE"),
    ],
)
def test_full_quantity_or_no_purchase(overrides, reason):
    p = profile(**overrides)
    row = run(p, BUY)
    assert (row.kind, row.reason, row.fill) == ("REJECTED", reason, None)
    assert row.state == fund(p).state


@pytest.mark.parametrize(
    ("ticket", "reason"),
    [
        (Buy(quote=quote(2), quantity=1, stop=D("90")), "STOP_CONFLICT"),
        (Sell(quote=quote(2), quantity=11), "INSUFFICIENT_SHARES"),
        (Watch(quote=quote(2, instrument_id="unknown")), "WRONG_INSTRUMENT"),
        (Watch(quote=quote(3)), "QUOTE_GAP"),
        (Watch(quote=quote(1)), "OLD_QUOTE"),
        (Watch(quote=quote(2, at=FRIDAY + timedelta(hours=6, minutes=30))), "OUTSIDE_SESSION"),
    ],
)
def test_invalid_action_keeps_original_cash_and_protection(ticket, reason):
    p = profile()
    row = run(p, BUY, ticket)
    assert (row.kind, row.reason, row.fill) == ("REJECTED", reason, None)
    assert row.state == run(p, BUY).state


@pytest.mark.parametrize("stop", ["100", "101", "99.99"])
def test_reject_entry_at_or_below_stop_including_crossed_spread(stop):
    p = profile()
    row = run(p, Buy(quote=quote(), quantity=1, stop=D(stop)))
    assert row.reason == "ENTRY_STOP_INVALID" and row.state == fund(p).state


def test_stale_future_and_backdated_tickets():
    p = profile()
    funded = fund(p).state
    now = BUY.quote.observed_at
    for age, reason in [(-1, "FUTURE_QUOTE"), (5, None), (6, "STALE_QUOTE")]:
        at = now + timedelta(seconds=age)
        row = apply(p, funded, command("b", 1, BUY, at=at), recorded_at=at)
        assert row.reason == reason
        assert row.state.shares == (0 if reason else 10)
    late = apply(p, funded, lifecycle()[0], recorded_at=TUESDAY)
    assert late.reason == "STALE_QUOTE" and late.state == funded


def test_fee_cannot_exceed_sale_and_slippage_is_not_deducted_twice():
    p = profile(slippage_bps=10)
    row = run(p, BUY, REDUCE)
    assert (row.fill.price, row.fill.gross, row.fill.fee) == (D("101.898"), D("407.59"), 1)
    assert row.state.settled == 998 and row.state.unsettled == D("406.59")
    assert row.state.cost == D("601.20") and row.state.realized == D("5.79")
    crash = Watch(quote=quote(2, "0.01", "0.02"))
    blocked = run(p, BUY, crash)
    assert blocked.reason == "FEE_EXCEEDS_GROSS" and blocked.state == run(p, BUY).state


@pytest.mark.parametrize("inexact", [False, True])
def test_money_rounding_is_local_and_half_even(inexact):
    p = profile(fee=D(0))
    ticket = Buy(quote=quote(1, "10", "10.005"), quantity=1, stop=D(9))
    with localcontext() as hostile:
        hostile.prec = 2
        hostile.rounding = ROUND_UP
        hostile.traps[Inexact] = True
        hostile.flags[Inexact] = inexact
        # A caller may have a conversion error. Keep its subcondition in the snapshot.
        hostile.traps[InvalidOperation] = True
        with pytest.raises(InvalidOperation):
            D("invalid")
        before = hostile.copy()
        row = run(p, ticket)
        assert (row.fill.gross, row.state.equity, row.state.unrealized) == (10, 2000, 0)
        assert hostile.prec == before.prec and hostile.rounding == before.rounding
        assert hostile.traps == before.traps and hostile.flags == before.flags


def test_quote_before_purchase_cannot_stop_the_new_position():
    p = profile()
    observed = BUY.quote.observed_at
    filled_at = observed + timedelta(seconds=4)
    entry = command("buy", 1, BUY, at=filled_at)
    held = apply(p, fund(p).state, entry, recorded_at=filled_at).state
    old = Watch(quote=quote(2, "90", "91", at=observed + timedelta(seconds=2)))
    for at, reason in ((observed, "OUT_OF_ORDER"), (filled_at, "OLD_QUOTE")):
        result = apply(p, held, command("stop", 2, old, at=at), recorded_at=TUESDAY)
        assert result.reason == reason and result.state == held


def test_settlement_on_day_without_trading_and_after_multiple_sales():
    p = profile(sessions=(profile().sessions[0],))
    sold = run(p, BUY, REDUCE, Sell(quote=quote(3, "103", "104"), quantity=6)).state
    assert sold.settled == 999 and sold.unsettled == 1024 and sold.shares == 0
    at = TUESDAY.replace(hour=0, minute=0)
    paid = apply(p, sold, command("all", 4, Settle(through_sequence=3), at=at), recorded_at=TUESDAY)
    assert [lot.amount for lot in paid.released] == [407, 617]
    assert (paid.state.settled, paid.state.unsettled, paid.state.realized) == (2023, 0, 23)


def test_cannot_open_with_protection_that_cannot_pay_the_exit_fee():
    ticket = Buy(quote=quote(1, "2", "2.01"), quantity=1, stop=D("0.50"))
    p = profile()
    row = run(p, ticket)
    assert row.reason == "FEE_EXCEEDS_GROSS" and row.state == fund(p).state
    entry = Buy(quote=ticket.quote, quantity=4, stop=D("0.50"))
    reduce = Sell(quote=quote(2, "2", "2.01"), quantity=3)
    partial = run(p, entry, reduce)
    assert partial.reason == "FEE_EXCEEDS_GROSS" and partial.state == run(p, entry).state


def test_unrepresentable_prices_balances_and_size_fail_closed():
    maximum = D("1000000000000000")
    p = profile(capital=maximum, max_exposure=maximum, max_stop_risk=maximum)
    high = quote(1, "999999999999", "1000000000000")
    for action in (
        Buy(quote=high, quantity=1001, stop=D(95)),
        Buy(quote=quote(1, "0.00001", "0.00002"), quantity=1, stop=D("0.000001")),
    ):
        row = run(p, action)
        assert row.reason == "NUMERIC_LIMIT" and row.state == fund(p).state
    large = Buy(quote=quote(), quantity=10**9, stop=D(95))
    extra = Buy(quote=quote(2), quantity=1, stop=D(95))
    assert run(p, large, extra).reason == "NUMERIC_LIMIT"
    assert run(p, BUY, Watch(quote=quote(2, "110", "111"))).reason == "NUMERIC_LIMIT"
    assert run(profile(slippage_bps=10), Buy(quote=high, quantity=1, stop=D(95))).reason == (
        "NUMERIC_LIMIT"
    )
    dust = Buy(quote=quote(1, "0.01", "0.02"), quantity=1, stop=D("0.001"))
    assert run(profile(fee=D(0)), dust).reason == "NUMERIC_LIMIT"


def test_cumulative_profit_cannot_overflow_the_posting_limit():
    p = profile(fee=D(0))
    first = Buy(quote=quote(1, "0.09", "0.10"), quantity=1000, stop=D("0.08"))
    bid = "600000000000"
    sale = Sell(quote=quote(2, bid, bid), quantity=1000)
    sold = run(p, first, sale)
    paid = apply(p, sold.state, lifecycle()[2], recorded_at=TUESDAY)
    other = Buy(quote=quote(3, "0.09", "0.10", at=TUESDAY), quantity=1000, stop=D("0.08"))
    bought = apply(p, paid.state, command("again", 4, other), recorded_at=TUESDAY)
    later = TUESDAY + timedelta(minutes=1)
    sell = Sell(quote=quote(4, bid, bid, at=later), quantity=1000)
    refused = apply(p, bought.state, command("over", 5, sell), recorded_at=later)
    assert refused.reason == "NUMERIC_LIMIT" and refused.state == bought.state


def test_conservation_blocks_an_inconsistent_starting_projection():
    p = profile()
    altered = fund(p).state.model_copy(update={"settled": D(3000)})
    buy = lifecycle()[0]
    with pytest.raises(ValueError, match="unreconciled"):
        apply(p, altered, buy, recorded_at=buy.effective_at)
