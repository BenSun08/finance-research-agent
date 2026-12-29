"""Reconcile complete synthetic books against integer cents and exact fractions."""

from decimal import Decimal
from fractions import Fraction
from random import Random

from finance_research_agent.folio.ledger import apply, fund
from finance_research_agent.folio.models import Buy, Sell, Settle

from .synthetic import TUESDAY, command, profile, quote

TICKS_PER_DOLLAR = 100_000_000
TICKS_PER_CENT = 1_000_000


def test_seeded_books_reconcile_each_fill_and_transfer():
    # The reference never calls the ledger's price, rounding or allocation helpers.
    rng = Random(4965)
    for book in range(100):
        fee, bps = rng.randrange(201), rng.randrange(76)
        terms = profile(
            capital=Decimal(100_000),
            fee=Decimal(fee).scaleb(-2),
            slippage_bps=bps,
            max_exposure=Decimal(100_000),
            max_stop_risk=Decimal(100_000),
        )
        row = fund(terms)
        cash = 10_000_000
        held = cost = pending = realized = 0

        for seq in range(1, 51):
            # Keep the price above protection. Ensure the last ticket is a full exit.
            buy = held == 0 or (seq < 50 and held < 150 and rng.randrange(2))
            if seq == 49:
                buy = True
            qty = rng.randint(1, 25) if buy else (held if seq == 50 else rng.randint(1, held))
            bid = rng.randrange(50 * TICKS_PER_DOLLAR, 170 * TICKS_PER_DOLLAR)
            ask = bid + rng.randrange(3_000_000)
            tick = quote(seq, Decimal(bid).scaleb(-8), Decimal(ask).scaleb(-8))
            ticket = (
                Buy(quote=tick, quantity=qty, stop=Decimal(25))
                if buy
                else Sell(quote=tick, quantity=qty)
            )
            request = command(f"fill-{seq}", seq, ticket)
            row = apply(terms, row.state, request, recorded_at=tick.observed_at)
            assert row.fill is not None, (book, seq, row.reason)

            reference = ask if buy else bid
            ticks = round(Fraction(reference * (10_000 + (bps if buy else -bps)), 10_000))
            gross = round(Fraction(qty * ticks, TICKS_PER_CENT))
            if buy:
                held += qty
                cash -= gross + fee
                cost += gross + fee
            else:
                removed = round(Fraction(cost * qty, held))
                cost -= removed
                held -= qty
                pending += gross - fee
                realized += gross - fee - removed

            market = round(Fraction(held * bid, TICKS_PER_CENT))
            s = row.state
            assert row.fill.price * TICKS_PER_DOLLAR == ticks
            assert row.fill.gross * 100 == gross
            assert (s.shares, s.cost * 100, s.realized * 100) == (held, cost, realized)
            assert (s.settled * 100, s.unsettled * 100) == (cash, pending)
            assert s.equity * 100 == cash + pending + market

        transfer = command("pay", 51, Settle(through_sequence=50), at=TUESDAY)
        paid = apply(terms, row.state, transfer, recorded_at=TUESDAY)
        assert paid.kind == "SETTLE"
        assert paid.state.settled * 100 == cash + pending == 10_000_000 + realized
        assert (paid.state.unsettled, paid.state.cost, paid.state.shares, paid.state.stop) == (
            0,
            0,
            0,
            None,
        )
