"""Read-only projections of a verified receipt prefix, in USD and UTC."""

from decimal import Decimal, localcontext
from typing import Literal

from pydantic import BaseModel, ConfigDict

from finance_research_agent.domain.types import UtcDatetime

from . import journal, tape
from .models import (
    ARITHMETIC,
    CENT,
    Balance,
    Command,
    Money,
    Price,
    Profile,
    Quote,
    Receipt,
)


class View(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Account(View):
    version: int
    settled: Money
    shares: int
    cost: Money
    stop: Price | None
    realized: Money
    last_quote: Quote | None
    unsettled: Money
    market_value: Money
    equity: Money
    unrealized: Money
    average_cost: Money | None
    return_percent: Money | None


class Point(View):
    command_id: str
    kind: str
    at: UtcDatetime
    bid: Price | None
    quantity: int | None
    price: Price | None
    fee: Money | None
    equity: Money


type MonitorStatus = Literal[
    "CURRENT", "STALE", "DISCONNECTED", "RECOVERING", "OUTSIDE_SESSION", "BLOCKED"
]


class Monitor(View):
    status: MonitorStatus
    reason: str | None
    checked_at: UtcDatetime | None
    through: UtcDatetime | None
    expires_in_ms: int


class Bid(View):
    at: UtcDatetime
    bid: Price


class Frame(View):
    profile: Profile
    cursor: int
    historical: bool
    account: Account
    event: Receipt
    previous: Balance | None
    protection_event: int | None
    timeline: tuple[Point, ...]
    quote_status: Literal["CURRENT", "CARRIED", "UNAVAILABLE", "STALE"]
    change: Money | None
    change_percent: Money | None
    next_step: Literal["WATCH", "SETTLE"] | None
    at_capacity: bool
    monitor: Monitor | None = None
    recent_bids: tuple[Bid, ...] = ()


class Update(View):
    cursor: int
    version: int
    quote: Quote | None
    health: Literal["OK"] = "OK"
    monitor: Monitor | None = None


def _rounded(value: Decimal) -> Decimal:
    # Small losses can round to a signed zero, which the wire types reject.
    rounded = value.quantize(CENT)
    return rounded.copy_abs() if rounded.is_zero() else rounded


def account(state: Balance) -> Account:
    with localcontext(ARITHMETIC):
        return Account(
            version=state.version,
            settled=state.settled,
            shares=state.shares,
            cost=state.cost,
            stop=state.stop,
            realized=state.realized,
            last_quote=state.last_quote,
            unsettled=state.unsettled,
            market_value=state.market_value,
            equity=state.equity,
            unrealized=state.unrealized,
            average_cost=_rounded(state.cost / state.shares) if state.shares else None,
            return_percent=_rounded(state.unrealized * 100 / state.cost) if state.cost else None,
        )


def _point(row: Receipt) -> Point:
    action = row.request.action if isinstance(row.request, Command) else None
    quote = (
        row.state.last_quote
        if action and action.kind != "SETTLE" and row.kind != "REJECTED"
        else None
    )
    return Point(
        command_id=row.command_id,
        kind=row.kind,
        at=row.request.effective_at if isinstance(row.request, Command) else row.request.funded_at,
        bid=quote.bid if quote else None,
        quantity=row.fill.quantity if row.fill else None,
        price=row.fill.price if row.fill else None,
        fee=row.fill.fee if row.fill else None,
        equity=row.state.equity,
    )


def project(
    rows: tuple[Receipt, ...],
    *,
    historical: bool,
    monitor: Monitor | None = None,
    mark: Quote | None = None,
    recent_bids: tuple[Bid, ...] = (),
) -> Frame:
    """The caller must cut off the prefix before projecting any numbers or controls."""
    state = rows[-1].state
    profile = rows[0].request
    if not isinstance(profile, Profile):
        raise journal.IntegrityFailure("missing funding profile")
    if historical and (monitor or mark or recent_bids):
        raise ValueError("live observation in a historical view")
    if mark is not None:
        state = state.model_copy(update={"last_quote": mark})
    last = state.last_quote
    timeline = tuple(map(_point, rows))
    # Increases and partial sales retain the opening order's protection.
    # Also expose that decision on the receipt which actually triggered it.
    protection_event = None
    if state.stop is not None or rows[-1].kind == "STOP":
        protection_event = next(
            i + 1
            for i in range(len(rows) - 1, 0, -1)
            if rows[i].kind == "BUY" and rows[i - 1].state.shares == 0
        )
    change = percent = None
    if last and profile.source == "SYNTHETIC":
        opening = next(
            (p.bid for p in timeline if p.bid and p.at.date() == last.observed_at.date()), last.bid
        )
        with localcontext(ARITHMETIC):
            delta = last.bid - opening
            change = _rounded(delta)
            percent = _rounded(delta * 100 / opening)
    full = len(rows) >= journal.MAX_RECORDS
    step = None if historical or full or monitor else tape.next_step(state, "next")
    return Frame(
        profile=profile,
        cursor=len(rows),
        historical=historical,
        account=account(state),
        event=rows[-1],
        previous=rows[-2].state if len(rows) > 1 else None,
        protection_event=protection_event,
        timeline=timeline,
        quote_status="UNAVAILABLE"
        if not last
        else "STALE"
        if monitor and monitor.status != "CURRENT"
        else "CARRIED"
        if last.observed_at < state.effective_at
        else "CURRENT",
        change=change,
        change_percent=percent,
        next_step=step.action.kind if step and step.action.kind in ("SETTLE", "WATCH") else None,
        at_capacity=full,
        monitor=monitor,
        recent_bids=recent_bids,
    )
