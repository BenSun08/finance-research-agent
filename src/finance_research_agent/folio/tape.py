"""A clock-stepped, fictional tape. No provider or host clock is consulted."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, localcontext

from .models import (
    ARITHMETIC,
    Balance,
    Buy,
    Command,
    Profile,
    Quote,
    Sell,
    Session,
    Settle,
    Watch,
)

FRIDAY = datetime(2025, 1, 17, 14, 30, tzinfo=UTC)
TUESDAY = FRIDAY + timedelta(days=4)
WEDNESDAY = TUESDAY + timedelta(days=1)
PROFILE = Profile(
    portfolio_id="folio-demo-v1",
    instrument_id="LUMA",
    funded_at=FRIDAY,
    capital=Decimal("2000.00"),
    fee=Decimal("1.00"),
    slippage_bps=0,
    max_exposure=Decimal("2000.00"),
    max_stop_risk=Decimal("150.00"),
    max_quote_age_seconds=5,
    sessions=tuple(
        Session(opens_at=t, closes_at=t + timedelta(hours=6, minutes=30))
        for t in (FRIDAY, TUESDAY, WEDNESDAY)
    ),
    settlement_dates=(
        FRIDAY.date(),
        TUESDAY.date(),
        WEDNESDAY.date(),
        date(2025, 1, 23),
    ),
)

# Minute endpoints in cents. The two example fills reproduce P1's 10-share
# entry and four-share reduction, with additional observations for the chart.
_CLOSES = (
    9742,
    9770,
    9751,
    9708,
    9690,
    9725,
    9781,
    9825,
    9804,
    9856,
    9905,
    9932,
    9896,
    9875,
    9922,
    9999,
    10048,
    10089,
    10023,
    9981,
    10014,
    9965,
    9918,
    9882,
    9815,
    9843,
    9812,
    9756,
    9785,
    9841,
    9893,
    9869,
    9948,
    9989,
    9960,
    10030,
    10071,
    10135,
    10096,
    10124,
    10172,
    10200,
    10253,
    10220,
    10297,
    10340,
    10287,
    10270,
    10209,
    10148,
    10190,
    10128,
    10091,
    10132,
    10162,
    10200,
)
_FIRST = 9710
START = FRIDAY + timedelta(minutes=len(_CLOSES))
_STEPS = (
    (START + timedelta(minutes=1), 10234),
    (START + timedelta(minutes=2), 10210),
    (START + timedelta(minutes=3), 10181),
    (START + timedelta(minutes=4), 10241),
    (START + timedelta(minutes=5), 10285),
    (TUESDAY, 9400),
    (TUESDAY + timedelta(minutes=1), 9465),
    (TUESDAY + timedelta(minutes=2), 9510),
    (WEDNESDAY, 9600),
)


def _quote(at: datetime, sequence: int, cents: int) -> Quote:
    return Quote(
        instrument_id=PROFILE.instrument_id,
        sequence=sequence,
        observed_at=at,
        bid=Decimal(cents) / 100,
        ask=Decimal(cents + 1) / 100,
    )


def seed() -> tuple[Command, ...]:
    """One opening observation, then three samples per minute, persisted before use."""
    samples = [_FIRST]
    for index, close in enumerate(_CLOSES):
        prior = samples[-1]
        low = min(prior, close) - (7 + index * 13 % 29)
        high = max(prior, close) + (9 + index * 7 % 32)
        samples.extend((low, high, close) if prior < close else (high, low, close))

    commands = []
    with localcontext(ARITHMETIC):
        for index, bid in enumerate(samples):
            at = FRIDAY + timedelta(seconds=index * 20)
            quote = _quote(at, index + 1, bid)
            action: Watch | Buy | Sell = Watch(quote=quote)
            if index == 16 * 3:
                action = Buy(quote=quote, quantity=10, stop=Decimal("95"))
            elif index == 42 * 3:
                action = Sell(quote=quote, quantity=4)
            commands.append(
                Command(
                    portfolio_id=PROFILE.portfolio_id,
                    command_id=f"sample-{quote.sequence}",
                    expected_version=quote.sequence,
                    effective_at=at,
                    action=action,
                )
            )
    return tuple(commands)


def next_step(state: Balance, command_id: str) -> Command | None:
    """Transfer matured proceeds before observing the next session's first bid."""
    last = state.last_quote
    if last is None:
        return None
    upcoming = next(((at, bid) for at, bid in _STEPS if at > last.observed_at), None)
    action: Watch | Settle
    if state.lots and (upcoming is None or state.lots[0].due <= upcoming[0].date()):
        at = datetime.combine(state.lots[0].due, FRIDAY.time(), tzinfo=UTC)
        action = Settle(through_sequence=last.sequence)
    elif upcoming:
        at, bid = upcoming
        with localcontext(ARITHMETIC):
            action = Watch(quote=_quote(at, last.sequence + 1, bid))
    else:
        return None
    return Command(
        portfolio_id=PROFILE.portfolio_id,
        command_id=command_id,
        expected_version=state.version,
        effective_at=at,
        action=action,
    )
