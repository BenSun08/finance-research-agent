"""Service-side quotes, recovery and confirmed protection on isolated paper books."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from finance_research_agent.folio.models import Observation, Session, Sizes
from finance_research_agent.folio.monitor import MonitoredWorkbench
from finance_research_agent.folio.quotes import FeedError, Page
from finance_research_agent.folio.workbench import Ticket

from .synthetic import profile

OPEN = datetime(2026, 12, 29, 14, 30, tzinfo=UTC)


class Market:
    """Controllable exchange, separate from the HTTP client and service clock."""

    def __init__(self):
        self.now = OPEN
        self.quotes = []
        self.online = True
        self.push("99.99")

    def push(self, bid, *, seconds=1, size=100, nanos=0):
        self.now += timedelta(seconds=seconds)
        q = Observation(
            source="ALPACA_IEX",
            instrument_id="SPY",
            observed_at=self.now,
            bid=D(bid),
            ask=D(bid) + D("0.01"),
            sizes=Sizes(bid=size, ask=size),
            submicro_ns=nanos,
        )
        self.quotes.append(q)
        return q

    def latest(self):
        if not self.online:
            raise FeedError("DISCONNECTED")
        return self.quotes[-1]

    def history(self, start, end, token=None, *, descending=False, limit=2000):
        if not self.online:
            raise FeedError("DISCONNECTED")
        selected = tuple(q for q in self.quotes if start <= q.stamp <= end)
        return Page((selected[::-1] if descending else selected)[:limit])


def policy(**changes):
    params = dict(
        profile="folio-iex-paper-v1",
        instrument_id="SPY",
        funded_at=OPEN,
        sessions=(Session(opens_at=OPEN, closes_at=OPEN + timedelta(hours=6, minutes=30)),),
        settlement_dates=(OPEN.date(), OPEN.date() + timedelta(days=1)),
    )
    return profile(**(params | changes))


def open_desk(root, market, **changes):
    return MonitoredWorkbench.open_feed(root, policy(**changes), market, clock=lambda: market.now)


def buy(desk, quantity=6):
    return desk.preview(
        Ticket(expected_version=desk.update().version, side="BUY", quantity=quantity, stop="95")
    )
