"""Provider-neutral regular-session quote reconciliation for local simulations."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Protocol

from finance_research_agent.domain.types import UtcDatetime, utc_datetime

from .models import Observation, Profile, Session, _Frozen, timestamp

# One sweep covers a bounded slice. Resume from the verified end, never a page token.
MAX_PAGES = 12
PAGE_SIZE = 2000
WINDOW = timedelta(minutes=2)
type Failure = Literal[
    "CREDENTIALS_MISSING",
    "AUTH_FAILED",
    "PERMISSION_DENIED",
    "RATE_LIMITED",
    "DISCONNECTED",
    "INVALID_QUOTE",
    "WRONG_FEED",
    "WRONG_INSTRUMENT",
    "OUTSIDE_SESSION",
    "FUTURE_QUOTE",
    "STALE_QUOTE",
    "HISTORY_INCOMPLETE",
    "HISTORY_CONFLICT",
    "HISTORY_LIMIT",
    "MONITOR_FAILED",
]


class FeedError(Exception):
    def __init__(self, code: Failure) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Page:
    quotes: tuple[Observation, ...]
    next_token: str | None = None


class QuoteSource(Protocol):
    """A subscription is bound to one instrument and feed at construction."""

    def latest(self) -> Observation: ...

    def history(
        self,
        start: str,
        end: str,
        token: str | None = None,
        *,
        descending: bool = False,
        limit: int = PAGE_SIZE,
    ) -> Page: ...


class QuotePolicy(Protocol):
    @property
    def instrument_id(self) -> str: ...

    @property
    def source(self) -> str: ...

    @property
    def sessions(self) -> tuple[Session, ...]: ...

    @property
    def max_quote_age_seconds(self) -> int: ...


class Checkpoint(_Frozen):
    """Persisted in the transaction that applies any resulting protective exit."""

    last: Observation | None
    through: UtcDatetime | None
    checked_at: UtcDatetime | None


@dataclass(frozen=True)
class Window:
    latest: Observation
    quotes: tuple[Observation, ...]
    through: datetime
    checked_at: datetime
    caught_up: bool


def validate(quote: Observation, profile: QuotePolicy, session: Session, now: datetime) -> None:
    if quote.source != profile.source:
        raise FeedError("WRONG_FEED")
    if quote.instrument_id != profile.instrument_id:
        raise FeedError("WRONG_INSTRUMENT")
    if quote.stamp > timestamp(now):
        raise FeedError("FUTURE_QUOTE")
    if not session.opens_at <= quote.observed_at < session.closes_at:
        raise FeedError("OUTSIDE_SESSION")


def fresh(quote: Observation, profile: QuotePolicy, now: datetime) -> Session:
    utc_datetime(now)
    session = next((s for s in profile.sessions if s.opens_at <= now < s.closes_at), None)
    if session is None:
        raise FeedError("OUTSIDE_SESSION")
    validate(quote, profile, session, now)
    if now - quote.observed_at > timedelta(seconds=profile.max_quote_age_seconds):
        raise FeedError("STALE_QUOTE")
    return session


def _ordered_history(
    source: QuoteSource,
    profile: QuotePolicy,
    session: Session,
    now: datetime,
    start: str,
    end: str,
    *,
    descending: bool,
) -> tuple[Observation, ...]:
    """Read all pages in the requested order, returning one chronological series."""
    token = None
    seen: set[str] = set()
    result: list[Observation] = []
    for _ in range(MAX_PAGES):
        page = source.history(start, end, token, descending=descending)
        if not 1 <= len(page.quotes) <= PAGE_SIZE:
            raise FeedError("HISTORY_INCOMPLETE")
        for quote in page.quotes:
            validate(quote, profile, session, now)
            if not start <= quote.stamp <= end:
                raise FeedError("HISTORY_CONFLICT")
            if result and quote == result[-1]:
                continue
            if result and (
                quote.stamp >= result[-1].stamp if descending else quote.stamp <= result[-1].stamp
            ):
                raise FeedError("HISTORY_CONFLICT")
            result.append(quote)
        token = page.next_token
        if token is None:
            if descending:
                result.reverse()
            return tuple(result)
        if not token or len(token) > 512 or token in seen:
            raise FeedError("HISTORY_INCOMPLETE")
        seen.add(token)
    raise FeedError("HISTORY_LIMIT")


def covered_quotes(
    source: QuoteSource,
    profile: QuotePolicy,
    session: Session,
    now: datetime,
    start: str,
    end: str,
    previous: Observation | None,
    target: Observation | None,
    *,
    recovering: bool = False,
) -> tuple[Observation, ...]:
    """Check the inclusive anchors. Recovery also checks the interior in reverse."""
    rows = _ordered_history(source, profile, session, now, start, end, descending=False)
    if (previous and rows[0] != previous) or (target and rows[-1] != target):
        raise FeedError("HISTORY_INCOMPLETE")
    if recovering or target is None:
        reverse = _ordered_history(source, profile, session, now, start, end, descending=True)
        if rows != reverse:
            raise FeedError("HISTORY_CONFLICT")
    return rows


def reconcile(
    source: QuoteSource,
    profile: Profile,
    cursor: Checkpoint,
    clock: Callable[[], datetime],
    *,
    span: timedelta = WINDOW,
    recovering: bool = False,
) -> Window:
    """Resolve the earliest missing slice. Only a verified fresh latest can enable tickets."""
    now = utc_datetime(clock())
    last = cursor.last
    since = cursor.through
    if cursor.checked_at and now < cursor.checked_at:
        raise FeedError("FUTURE_QUOTE")
    session = next(
        (
            s
            for s in profile.sessions
            if s.opens_at <= now and (since if since is not None else now) < s.closes_at
        ),
        None,
    )
    if session is None:
        raise FeedError("OUTSIDE_SESSION")
    previous = last if last and last.observed_at >= session.opens_at else None
    begin = max(since or now, session.opens_at)
    stop = min(session.closes_at, begin + span)
    active = now < stop
    start = previous.stamp if previous else timestamp(session.opens_at)
    target = None
    if active:
        target = source.latest()
        # A quote can occur while the HTTPS request is in flight.
        retrieved = utc_datetime(clock())
        if retrieved < now:
            raise FeedError("FUTURE_QUOTE")
        now = retrieved
        validate(target, profile, session, now)
        end = target.stamp
        if end < start or (previous and end == start and previous != target):
            raise FeedError("HISTORY_CONFLICT")
        if not last:
            # A never-traded book has no earlier protection. Test recent history too.
            start = timestamp(max(session.opens_at, target.observed_at - timedelta(seconds=1)))
        through = max(since, target.observed_at) if since else target.observed_at
    else:
        # During downtime the provider's latest may already belong to extended hours
        # or another day. Verify the entire closed slice in both directions.
        end = timestamp(stop - timedelta(microseconds=1), 999)
        through = stop
    if last and now - last.observed_at > timedelta(seconds=profile.max_quote_age_seconds):
        recovering = True
    rows = covered_quotes(
        source,
        profile,
        session,
        now,
        start,
        end,
        previous,
        target,
        recovering=last is not None and recovering,
    )
    checked = utc_datetime(clock())
    if checked < now:
        raise FeedError("FUTURE_QUOTE")
    return Window(rows[-1], rows[1:] if previous else rows, through, checked, active)
