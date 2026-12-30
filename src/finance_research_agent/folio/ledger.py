"""Pure simulated transitions for intraday quotes. All amounts are USD."""

from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext

from finance_research_agent.domain.types import utc_datetime

from .models import (
    ARITHMETIC,
    CENT,
    MAX_MONEY,
    MAX_PRICE,
    MAX_SHARES,
    TICK,
    Balance,
    Buy,
    Command,
    Fill,
    Lot,
    Profile,
    Quote,
    Reason,
    Receipt,
    Sell,
    Settle,
    Watch,
    timestamp,
)


class _Declined(Exception):
    def __init__(self, reason: Reason) -> None:
        self.reason = reason


def fund(profile: Profile) -> Receipt:
    return Receipt(
        request=profile,
        recorded_at=profile.funded_at,
        kind="FUND",
        state=Balance(version=1, effective_at=profile.funded_at, settled=profile.capital),
    )


def _check_quote(
    profile: Profile, before: Balance, quote: Quote, effective_at: datetime, checked_at: datetime
) -> None:
    if quote.instrument_id != profile.instrument_id:
        raise _Declined("WRONG_INSTRUMENT")
    if quote.source != profile.source:
        raise _Declined("WRONG_FEED")
    last = before.last_quote
    expected = last.sequence + 1 if last else 1
    if (
        quote.sequence < expected
        or quote.observed_at < before.effective_at
        or (last and quote.stamp < last.stamp)
    ):
        raise _Declined("OLD_QUOTE")
    if quote.sequence > expected:
        raise _Declined("QUOTE_GAP")
    if quote.observed_at > effective_at:
        raise _Declined("FUTURE_QUOTE")
    if checked_at - quote.observed_at > timedelta(seconds=profile.max_quote_age_seconds):
        raise _Declined("STALE_QUOTE")
    if not any(
        session.opens_at <= quote.observed_at and checked_at < session.closes_at
        for session in profile.sessions
    ):
        raise _Declined("OUTSIDE_SESSION")


def _model_price(reference: Decimal, bps: int) -> Decimal:
    price = (reference * (10_000 + bps) / 10_000).quantize(TICK)
    if price <= 0 or price > MAX_PRICE:
        raise _Declined("NUMERIC_LIMIT")
    return price


def _fill(profile: Profile, quote: Quote, shares: int, *, buy: bool) -> Fill:
    if quote.sizes and shares > (quote.sizes.ask if buy else quote.sizes.bid):
        raise _Declined("INSUFFICIENT_SIZE")
    reference = quote.ask if buy else quote.bid
    price = _model_price(reference, profile.slippage_bps if buy else -profile.slippage_bps)
    gross = (shares * price).quantize(CENT)
    if gross <= 0 or gross > MAX_MONEY:
        raise _Declined("NUMERIC_LIMIT")
    return Fill(quantity=shares, reference=reference, price=price, gross=gross, fee=profile.fee)


def _protected_exit(profile: Profile, shares: int, stop: Decimal) -> Decimal:
    price = _model_price(stop, -profile.slippage_bps)
    gross = (shares * price).quantize(CENT)
    if gross < profile.fee:
        raise _Declined("FEE_EXCEEDS_GROSS")
    if gross <= 0:
        raise _Declined("NUMERIC_LIMIT")
    return price


def _purchase(profile: Profile, state: Balance, buy: Buy) -> tuple[Balance, Fill]:
    fill = _fill(profile, buy.quote, buy.quantity, buy=True)
    if buy.stop >= fill.price or buy.stop >= buy.quote.bid:
        raise _Declined("ENTRY_STOP_INVALID")
    if state.stop is not None and buy.stop != state.stop:
        raise _Declined("STOP_CONFLICT")
    cost = fill.gross + fill.fee
    if cost > state.settled:
        raise _Declined("CASH_LIMIT")
    shares = state.shares + buy.quantity
    if shares > MAX_SHARES or state.cost + cost > MAX_MONEY:
        raise _Declined("NUMERIC_LIMIT")
    if shares * fill.price > profile.max_exposure:
        raise _Declined("EXPOSURE_LIMIT")
    exit_price = _protected_exit(profile, shares, buy.stop)
    if shares * (fill.price - exit_price) + profile.fee > profile.max_stop_risk:
        raise _Declined("RISK_LIMIT")
    return state.model_copy(
        update=dict(
            settled=state.settled - cost,
            shares=shares,
            cost=state.cost + cost,
            stop=buy.stop,
        )
    ), fill


def _sale(
    profile: Profile, state: Balance, quote: Quote, shares: int, source_id: str, due: date
) -> tuple[Balance, Fill]:
    if shares > state.shares:
        raise _Declined("INSUFFICIENT_SHARES")
    fill = _fill(profile, quote, shares, buy=False)
    net = fill.gross - fill.fee
    if net < 0:
        raise _Declined("FEE_EXCEEDS_GROSS")
    remaining = state.shares - shares
    if remaining and state.stop is not None:
        _protected_exit(profile, remaining, state.stop)
    # Keep the residual cents in the open lot until its final share is sold.
    removed = (state.cost * shares / state.shares).quantize(CENT) if remaining else state.cost
    realized = state.realized + net - removed
    if realized.copy_abs() > MAX_MONEY:
        raise _Declined("NUMERIC_LIMIT")
    lot = Lot(source_id=source_id, amount=net, due=due)
    return state.model_copy(
        update=dict(
            shares=remaining,
            stop=state.stop if remaining else None,
            cost=state.cost - removed,
            realized=realized,
            lots=(*state.lots, lot),
        )
    ), fill


def _advance(profile: Profile, before: Balance, request: Command, recorded_at: datetime) -> Receipt:
    at = request.effective_at
    if request.expected_version != before.version:
        raise _Declined("STALE_VERSION")
    if at < before.effective_at:
        raise _Declined("OUT_OF_ORDER")
    state = before.model_copy(update={"version": before.version + 1, "effective_at": at})
    matured = tuple(lot for lot in before.lots if lot.due <= at.date())
    action = request.action
    if isinstance(action, Settle):
        if not matured:
            raise _Declined("NOT_DUE")
        # Advancing the clock past an unprocessed quote could strand a historical stop.
        if before.last_quote is None or action.through_sequence != before.last_quote.sequence:
            raise _Declined("QUOTE_GAP")
        cash = sum((lot.amount for lot in matured), before.settled)
        pending = tuple(lot for lot in before.lots if lot.due > at.date())
        state = state.model_copy(update={"settled": cash, "lots": pending})
        return Receipt(
            request=request, recorded_at=recorded_at, kind="SETTLE", state=state, released=matured
        )
    # Only already-confirmed protection can act on a recovered historical quote.
    quote = action.quote
    if quote.sizes and quote.stamp > timestamp(recorded_at):
        raise _Declined("FUTURE_QUOTE")
    checked_at = at if isinstance(action, Watch) else recorded_at
    _check_quote(profile, before, quote, at, checked_at)
    if matured:
        raise _Declined("SETTLEMENT_REQUIRED")
    state = state.model_copy(update={"last_quote": quote})
    triggered = before.stop is not None and quote.bid <= before.stop
    if isinstance(action, Watch) and not triggered:
        return Receipt(request=request, recorded_at=recorded_at, kind="MARK", state=state)

    due = next((day for day in profile.settlement_dates if day > at.date()), None)
    if due is None or at.date() < profile.settlement_dates[0]:
        raise _Declined("CALENDAR_UNAVAILABLE")
    if isinstance(action, Buy) and not triggered:
        state, fill = _purchase(profile, state, action)
        return Receipt(request=request, recorded_at=recorded_at, kind="BUY", state=state, fill=fill)

    # A stop wins a race against any ticket on the same quote. One fill, one fee.
    shares = action.quantity if isinstance(action, Sell) and not triggered else before.shares
    state, fill = _sale(profile, state, quote, shares, request.command_id, due)
    return Receipt(
        request=request,
        recorded_at=recorded_at,
        state=state,
        fill=fill,
        kind="STOP" if triggered else "SELL",
        reason="SUPERSEDED_BY_STOP" if triggered and not isinstance(action, Watch) else None,
    )


def apply(profile: Profile, before: Balance, request: Command, *, recorded_at: datetime) -> Receipt:
    """Apply one validated instruction or retain its rejection without advancing the book."""
    if request.portfolio_id != profile.portfolio_id:
        raise ValueError("wrong portfolio")
    if utc_datetime(recorded_at) < request.effective_at:
        raise ValueError("cannot record a future instruction")
    with localcontext(ARITHMETIC):
        try:
            receipt = _advance(profile, before, request, recorded_at)
            state = receipt.state
            if state.equity > MAX_MONEY:
                raise _Declined("NUMERIC_LIMIT")
            if (
                state.equity != profile.capital + state.realized + state.unrealized
                or bool(state.shares) != (state.stop is not None)
                or (not state.shares and state.cost != 0)
            ):
                raise ValueError("unreconciled simulated ledger")
            return receipt
        except _Declined as error:
            return Receipt(
                request=request,
                recorded_at=recorded_at,
                kind="REJECTED",
                state=before,
                reason=error.reason,
            )
