"""Independent USD statement for the P1 handoff, followed through liquidation."""

import csv
import sys
from decimal import Decimal as D

from finance_research_agent.domain.types import canonical_bytes
from finance_research_agent.folio.journal import Journal

from .synthetic import TUESDAY, WEDNESDAY, lifecycle, profile

# Manual oracle. The first sale removes 400.40 of the 1,001.00 acquisition cost.
# The stop then removes the entire 600.60 remainder for net proceeds of 563.
EXPECTED = (
    ("FUND", 0, "-", 0, 2000, 0, 0, "0", "-", "0", "0", 2000),
    ("BUY", 10, "100", 1, 999, 0, 10, "1001", "95", "0", "-1.10", "1998.90"),
    ("SELL", -4, "102", 1, 999, 407, 6, "600.60", "95", "6.60", "11.40", 2018),
    ("SETTLE", 0, "-", 0, 1406, 0, 6, "600.60", "95", "6.60", "11.40", 2018),
    ("STOP", -6, "94", 1, 1406, 563, 0, "0", "-", "-31", "0", 1969),
    ("SETTLE", 0, "-", 0, 1969, 0, 0, "0", "-", "-31", "0", 1969),
)


def test_transaction_statement(tmp_path, capsys):
    book = Journal.create(tmp_path, profile())
    original = list(book.replay())
    for request in lifecycle():
        original.append(book.submit(request, recorded_at=request.effective_at))

    # Reopen using only persisted data. Compare every event and balance, not just final cash.
    history = Journal(tmp_path).replay()
    assert [canonical_bytes(row) for row in history] == [canonical_bytes(row) for row in original]
    assert history[2].state.lots[0].due == TUESDAY.date()
    assert history[4].state.lots[0].due == WEDNESDAY.date()

    rows = []
    for version, (row, expected) in enumerate(zip(history, EXPECTED, strict=True), 1):
        event, delta, price, fee, cash, pending, qty, cost, stop, pnl, unrealized, equity = expected
        s = row.state
        assert (row.kind, s.version, row.reason) == (event, version, None)
        fill = row.fill
        if delta:
            assert (fill.quantity, fill.price, fill.fee) == (abs(delta), D(price), fee)
            assert fill.gross == abs(delta) * D(price)
        else:
            assert fill is None
        assert (s.settled, s.unsettled, s.shares, s.cost) == (cash, pending, qty, D(cost))
        assert s.stop == (None if stop == "-" else D(stop))
        assert (s.realized, s.unrealized, s.equity) == (D(pnl), D(unrealized), D(equity))
        difference = s.equity - D("2000") - s.realized - s.unrealized
        assert difference == 0
        prior = history[version - 2].state if version > 1 else None
        change = s.shares - (prior.shares if prior else 0)
        assert change == delta
        quote = s.last_quote
        rows.append(
            {
                "simulation": "SYNTHETIC",
                "currency": "USD",
                "effective_utc": s.effective_at.isoformat(),
                "id": row.command_id,
                "event": row.kind,
                "share_delta": change,
                "fill": f"{fill.price:.8f}" if fill else "",
                "gross": f"{fill.gross:.2f}" if fill else "",
                "fee": f"{fill.fee:.2f}" if fill else "0.00",
                "settled": f"{s.settled:.2f}",
                "unsettled": f"{s.unsettled:.2f}",
                "released_lots": " ".join(lot.source_id for lot in row.released),
                "shares": s.shares,
                "cost": f"{s.cost:.2f}",
                "stop": f"{s.stop:.2f}" if s.stop else "",
                "bid": f"{quote.bid:.2f}" if quote else "",
                "mark_utc": quote.observed_at.isoformat() if quote else "",
                "market_value": f"{s.market_value:.2f}",
                "realized": f"{s.realized:.2f}",
                "unrealized": f"{s.unrealized:.2f}",
                "equity": f"{s.equity:.2f}",
                "difference": f"{difference:.2f}",
            }
        )

    with capsys.disabled():
        print("\nFolio synthetic simulation • USD • verified offline replay")
        writer = csv.DictWriter(sys.stdout, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
