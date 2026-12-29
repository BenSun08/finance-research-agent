"""A fictional common stock, fixed UTC sessions and a separate settlement calendar."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

from finance_research_agent.folio.models import (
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


def profile(**overrides) -> Profile:
    values = dict(
        portfolio_id="paper-1",
        instrument_id="synthetic-common-1",
        funded_at=FRIDAY,
        capital=D("2000.00"),
        fee=D("1.00"),
        slippage_bps=0,
        max_exposure=D("2000.00"),
        max_stop_risk=D("150.00"),
        max_quote_age_seconds=5,
        sessions=tuple(
            Session(opens_at=t, closes_at=t + timedelta(hours=6, minutes=30))
            for t in (FRIDAY, TUESDAY)
        ),
        settlement_dates=(date(2025, 1, 17), date(2025, 1, 21), date(2025, 1, 22)),
    )
    return Profile(**(values | overrides))


def quote(sequence=1, bid="99.99", ask="100", *, at=None, **overrides) -> Quote:
    return Quote(
        **(
            dict(
                instrument_id="synthetic-common-1",
                sequence=sequence,
                observed_at=at or FRIDAY + timedelta(minutes=sequence),
                bid=D(bid),
                ask=D(ask),
            )
            | overrides
        )
    )


def command(key, version, action, *, at=None) -> Command:
    return Command(
        portfolio_id="paper-1",
        command_id=key,
        expected_version=version,
        effective_at=at or action.quote.observed_at,
        action=action,
    )


def lifecycle() -> tuple[Command, ...]:
    return (
        command("open", 1, Buy(quote=quote(), quantity=10, stop=D("95"))),
        command("reduce", 2, Sell(quote=quote(2, "102", "102.01"), quantity=4)),
        command("pay-1", 3, Settle(through_sequence=2), at=TUESDAY),
        command("gap", 4, Watch(quote=quote(3, "94", "94.01", at=TUESDAY + timedelta(minutes=1)))),
        command("pay-2", 5, Settle(through_sequence=3), at=WEDNESDAY),
    )
