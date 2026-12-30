"""Opt-in, read-only quote entitlement check. No journal, raw payload or account call."""

import argparse
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256

from finance_research_agent.adapters.alpaca_quotes import IexQuotes
from finance_research_agent.adapters.exchange_calendar import ExchangeCalendarAdapter
from finance_research_agent.application.market_collection import resolve_completed_session_window
from finance_research_agent.application.ports import TradingCalendar
from finance_research_agent.domain.types import canonical_bytes
from finance_research_agent.settings import Settings

from .models import Observation, Session, timestamp
from .quotes import FeedError, QuoteSource, covered_quotes, fresh, validate


@dataclass(frozen=True)
class ProbeScope:
    instrument_id: str
    sessions: tuple[Session, ...]
    source: str = "ALPACA_IEX"
    max_quote_age_seconds: int = 5


def trading_session(calendar: TradingCalendar, day: date) -> Session:
    opened, closed = calendar.session_open_close(day)
    return Session(opens_at=opened, closes_at=closed)


def _summary(rows: tuple[Observation, ...]) -> dict[str, str | int]:
    return {
        "status": "MATCHED",
        "count": len(rows),
        "start": rows[0].stamp,
        "end": rows[-1].stamp,
        "sha256": sha256(b"\n".join(map(canonical_bytes, rows))).hexdigest(),
    }


def probe(
    symbol: str, source: QuoteSource, calendar: TradingCalendar, clock: Callable[[], datetime]
) -> dict[str, object]:
    """Distinguish a current quote, a same-feed bridge and an older history sample."""
    checked = clock()
    day = checked.date()
    current = trading_session(calendar, day) if calendar.is_trading_day(day) else None
    (prior,) = resolve_completed_session_window(calendar, before=day, session_count=1)
    previous = trading_session(calendar, prior)
    scope = ProbeScope(symbol, (previous, current) if current else (previous,))
    report: dict[str, object] = {
        "latest": "OUTSIDE_SESSION",
        "recent_history": "NOT_TESTED",
        "previous_session": "NOT_TESTED",
    }
    left = None
    if current and current.opens_at <= checked < current.closes_at:
        try:
            sample = source.latest()
            retrieved = clock()
            fresh(sample, scope, retrieved)
            left = sample
            report.update(latest="FRESH", observed=sample.stamp, retrieved=timestamp(retrieved))
        except FeedError as error:
            report["latest"] = error.code
            if error.code in ("CREDENTIALS_MISSING", "AUTH_FAILED", "RATE_LIMITED"):
                return report

    try:
        end = timestamp(previous.closes_at - timedelta(microseconds=1), 999)
        tail = source.history(timestamp(previous.opens_at), end, descending=True, limit=1)
        if len(tail.quotes) != 1:
            raise FeedError("HISTORY_INCOMPLETE")
        target = tail.quotes[0]
        validate(target, scope, previous, clock())
        start = max(previous.opens_at, target.observed_at - timedelta(seconds=1))
        rows = covered_quotes(source, scope, previous, clock(), timestamp(start), end, None, target)
        report["previous_session"] = _summary(rows)
    except FeedError as error:
        report["previous_session"] = error.code
        if error.code == "RATE_LIMITED":
            return report

    if left and current:
        try:
            right = source.latest()
            now = clock()
            fresh(right, scope, now)
            if right.stamp <= left.stamp:
                raise FeedError("HISTORY_INCOMPLETE")
            rows = covered_quotes(
                source, scope, current, now, left.stamp, right.stamp, left, right, recovering=True
            )
            report["recent_history"] = _summary(rows)
        except FeedError as error:
            report["recent_history"] = error.code
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True, help="Read market data only")
    parser.add_argument("--symbol", default="SPY")
    args = parser.parse_args()

    def clock() -> datetime:
        return datetime.now(UTC)

    result: dict[str, object] = {
        "source": "ALPACA_IEX",
        "coverage": "SINGLE_EXCHANGE",
        "checked_at": timestamp(clock()),
        "unit_contract": "SHARES_SINCE_2025-11-03",
        "retention_permission": "UNVERIFIED",
        "simulation_only": True,
        "recent_history": "NOT_TESTED",
        "previous_session": "NOT_TESTED",
    }
    try:
        settings = Settings()
        source = IexQuotes(settings, args.symbol)
        result["symbol"] = args.symbol
        if "MISSING" in settings.status().values():
            result["latest"] = "CREDENTIALS_MISSING"
        else:
            result.update(probe(args.symbol, source, ExchangeCalendarAdapter(), clock))
    except (ValueError, OSError):
        result["latest"] = "CONFIGURATION_UNAVAILABLE"
    except RuntimeError:
        result["latest"] = "CALENDAR_UNAVAILABLE"
    print(json.dumps(result, sort_keys=True))
    if not (
        result.get("latest") == "FRESH"
        and isinstance(result.get("recent_history"), dict)
        and isinstance(result.get("previous_session"), dict)
    ):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
