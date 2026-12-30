"""Immutable internal records for a single-instrument USD simulation."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import (
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    FloatOperation,
    InvalidOperation,
    Overflow,
    Underflow,
    localcontext,
)
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    ValidationInfo,
    model_validator,
)

from finance_research_agent.domain.models import Identifier
from finance_research_agent.domain.types import UtcDatetime, decimal_json

CENT = Decimal("0.01")
TICK = Decimal("0.00000001")
MAX_MONEY = Decimal("1000000000000000")
MAX_PRICE = Decimal("1000000000000")
MAX_SHARES = 1_000_000_000
ARITHMETIC = Context(
    prec=34,
    rounding=ROUND_HALF_EVEN,
    Emin=-99,
    Emax=99,
    clamp=0,
    traps=[FloatOperation, InvalidOperation, DivisionByZero, Overflow, Underflow],
)


def _number(value: object, info: ValidationInfo, unit: Decimal, limit: Decimal) -> Decimal:
    if (
        info.mode == "json"
        and isinstance(value, str)
        and re.fullmatch(r"-?[0-9]{1,16}(?:\.[0-9]{1,8})?", value)
    ):
        value = Decimal(value)
    if (
        not isinstance(value, Decimal)
        or not value.is_finite()
        or (value.is_zero() and value.is_signed())
        or value.copy_abs() > limit
        or int(value.as_tuple().exponent) < int(unit.as_tuple().exponent)
    ):
        raise ValueError("expected a bounded fixed-point Decimal, encoded as a string in JSON")
    with localcontext(ARITHMETIC):
        return value.quantize(unit)


def _money(value: object, info: ValidationInfo) -> Decimal:
    return _number(value, info, CENT, MAX_MONEY)


def _price(value: object, info: ValidationInfo) -> Decimal:
    return _number(value, info, TICK, MAX_PRICE)


Money = Annotated[Decimal, BeforeValidator(_money), PlainSerializer(decimal_json, when_used="json")]
Cash = Annotated[Money, Field(ge=0)]
Price = Annotated[
    Decimal, BeforeValidator(_price), Field(gt=0), PlainSerializer(decimal_json, when_used="json")
]
Quantity = Annotated[int, Field(gt=0, le=MAX_SHARES)]


class _Frozen(BaseModel):
    model_config = ConfigDict(
        strict=True,
        frozen=True,
        extra="forbid",
        revalidate_instances="always",
        validate_default=True,
    )


class Session(_Frozen):
    opens_at: UtcDatetime
    closes_at: UtcDatetime

    @model_validator(mode="after")
    def valid_session(self) -> Self:
        if (
            self.opens_at >= self.closes_at
            or self.opens_at.date() != self.closes_at.date()
            or self.opens_at.weekday() >= 5
        ):
            raise ValueError("expected a single regular weekday session")
        return self


class Profile(_Frozen):
    """All economic inputs are explicit. No external configuration is consulted."""

    profile: Literal["folio-synthetic-v1", "folio-iex-paper-v1"] = "folio-synthetic-v1"
    currency: Literal["USD"] = "USD"
    portfolio_id: Identifier
    instrument_id: Identifier
    funded_at: UtcDatetime
    capital: Annotated[Money, Field(gt=0)]
    fee: Cash
    slippage_bps: Annotated[int, Field(ge=0, lt=10_000)]
    max_exposure: Annotated[Money, Field(gt=0)]
    max_stop_risk: Annotated[Money, Field(gt=0)]
    max_quote_age_seconds: Annotated[int, Field(gt=0, le=60)]
    sessions: Annotated[tuple[Session, ...], Field(min_length=1, max_length=64)]
    settlement_dates: Annotated[tuple[date, ...], Field(min_length=1, max_length=128)]

    @property
    def source(self) -> Literal["SYNTHETIC", "ALPACA_IEX"]:
        return "ALPACA_IEX" if self.profile == "folio-iex-paper-v1" else "SYNTHETIC"

    @model_validator(mode="after")
    def ordered_calendars(self) -> Self:
        days = tuple(s.opens_at.date() for s in self.sessions)
        for dates in (days, self.settlement_dates):
            if tuple(sorted(set(dates))) != dates or any(d.weekday() >= 5 for d in dates):
                raise ValueError("calendar dates must be unique increasing weekdays")
        if self.source == "ALPACA_IEX" and (
            self.max_quote_age_seconds > 5
            or not re.fullmatch(r"[A-Z][A-Z0-9]{0,9}", self.instrument_id)
            or self.funded_at > self.sessions[0].opens_at
            or self.settlement_dates[0] > days[0]
            or self.settlement_dates[-1] <= days[-1]
        ):
            raise ValueError("invalid monitored instrument, freshness or calendar coverage")
        return self


class Sizes(_Frozen):
    unit: Literal["SHARES"] = "SHARES"
    bid: Quantity
    ask: Quantity


def timestamp(at: datetime, submicro_ns: int = 0) -> str:
    return f"{at:%Y-%m-%dT%H:%M:%S.%f}{submicro_ns:03d}Z"


class Observation(_Frozen):
    """A raw two-sided quote, independent of the ledger's command sequence."""

    source: Literal["SYNTHETIC", "ALPACA_IEX"] = "SYNTHETIC"
    basis: Literal["RAW"] = "RAW"
    instrument_id: Identifier
    observed_at: UtcDatetime
    bid: Price
    ask: Price
    sizes: Sizes | None = Field(default=None, exclude_if=lambda value: value is None)
    # Preserve the REST timestamp's last three digits without changing P1/P2 receipts.
    submicro_ns: int = Field(default=0, ge=0, le=999, exclude_if=lambda value: value == 0)

    @property
    def stamp(self) -> str:
        return timestamp(self.observed_at, self.submicro_ns)

    def numbered(self, sequence: int) -> Quote:
        return Quote(**self.model_dump(exclude={"sequence"}), sequence=sequence)

    @model_validator(mode="after")
    def uncrossed(self) -> Self:
        if self.bid > self.ask:
            raise ValueError("crossed quote")
        if self.source == "SYNTHETIC" and (self.sizes or self.submicro_ns):
            raise ValueError("unexpected provider attributes on a synthetic quote")
        if self.source == "ALPACA_IEX" and (
            self.sizes is None or self.observed_at.date() < date(2025, 11, 3)
        ):
            raise ValueError("IEX requires verified share units")
        return self


class Quote(Observation):
    sequence: Annotated[int, Field(gt=0, le=1_000_000_000)]

    def observation(self) -> Observation:
        return Observation.model_validate(self.model_dump(exclude={"sequence"}))


class Buy(_Frozen):
    kind: Literal["BUY"] = "BUY"
    quote: Quote
    quantity: Quantity
    stop: Price


class Sell(_Frozen):
    kind: Literal["SELL"] = "SELL"
    quote: Quote
    quantity: Quantity


class Watch(_Frozen):
    """Observe a quote for an already confirmed protective stop."""

    kind: Literal["WATCH"] = "WATCH"
    quote: Quote


class Settle(_Frozen):
    """The final ledger quote expected before this settlement transfer."""

    kind: Literal["SETTLE"] = "SETTLE"
    through_sequence: Annotated[int, Field(ge=0, le=1_000_000_000)]


class Command(_Frozen):
    portfolio_id: Identifier
    command_id: Identifier
    expected_version: Annotated[int, Field(ge=1)]
    effective_at: UtcDatetime
    action: Annotated[Buy | Sell | Watch | Settle, Field(discriminator="kind")]


class Lot(_Frozen):
    source_id: Identifier
    due: date
    amount: Cash


class Fill(_Frozen):
    quantity: Quantity
    reference: Price
    price: Price
    gross: Cash
    fee: Cash


class Balance(_Frozen):
    version: Annotated[int, Field(ge=1)]
    effective_at: UtcDatetime
    settled: Cash
    lots: tuple[Lot, ...] = ()
    shares: Annotated[int, Field(ge=0, le=MAX_SHARES)] = 0
    cost: Cash = Decimal(0)
    stop: Price | None = None
    realized: Money = Decimal(0)
    last_quote: Quote | None = None

    @property
    def unsettled(self) -> Decimal:
        with localcontext(ARITHMETIC):
            return sum((lot.amount for lot in self.lots), Decimal("0.00"))

    @property
    def market_value(self) -> Decimal:
        with localcontext(ARITHMETIC):
            if self.last_quote is None:
                return Decimal("0.00")
            return (self.shares * self.last_quote.bid).quantize(CENT)

    @property
    def unrealized(self) -> Decimal:
        with localcontext(ARITHMETIC):
            return self.market_value - self.cost

    @property
    def equity(self) -> Decimal:
        with localcontext(ARITHMETIC):
            return self.settled + self.unsettled + self.market_value


Reason = Literal[
    "STALE_VERSION",
    "OUT_OF_ORDER",
    "NOT_DUE",
    "SETTLEMENT_REQUIRED",
    "CALENDAR_UNAVAILABLE",
    "WRONG_INSTRUMENT",
    "WRONG_FEED",
    "INSUFFICIENT_SIZE",
    "OLD_QUOTE",
    "QUOTE_GAP",
    "FUTURE_QUOTE",
    "STALE_QUOTE",
    "OUTSIDE_SESSION",
    "ENTRY_STOP_INVALID",
    "STOP_CONFLICT",
    "CASH_LIMIT",
    "EXPOSURE_LIMIT",
    "RISK_LIMIT",
    "NUMERIC_LIMIT",
    "INSUFFICIENT_SHARES",
    "FEE_EXCEEDS_GROSS",
    "SUPERSEDED_BY_STOP",
]


class Receipt(_Frozen):
    """One auditable instruction, its outcome and its complete post-event projection."""

    request: Profile | Command
    recorded_at: UtcDatetime
    kind: Literal["FUND", "BUY", "SELL", "STOP", "MARK", "SETTLE", "REJECTED"]
    state: Balance
    reason: Reason | None = None
    fill: Fill | None = None
    released: tuple[Lot, ...] = ()

    @property
    def command_id(self) -> str:
        return "funding" if isinstance(self.request, Profile) else self.request.command_id
