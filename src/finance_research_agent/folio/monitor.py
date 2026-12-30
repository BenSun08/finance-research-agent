"""A service-owned quote monitor. Browser sessions never own protection or market time."""

import sqlite3
from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from threading import Event, Lock
from time import monotonic
from typing import Self

from . import journal
from .models import Balance, Buy, Command, Observation, Profile, Quote, Receipt, Sell, Settle, Watch
from .monitored_book import Blocked, MonitoredBook, Snapshot
from .quotes import WINDOW, Checkpoint, FeedError, QuoteSource, Window, fresh, reconcile
from .views import Bid, Frame, Monitor, MonitorStatus, Update, project
from .workbench import Advance, Preview, Ticket, Unavailable, Workbench

RECENT_BIDS = 180
_STATUS: dict[str | None, MonitorStatus] = {
    None: "CURRENT",
    "STALE_QUOTE": "STALE",
    "DISCONNECTED": "DISCONNECTED",
    "OUTSIDE_SESSION": "OUTSIDE_SESSION",
    "RECOVERING": "RECOVERING",
    "HISTORY_INCOMPLETE": "RECOVERING",
    "HISTORY_LIMIT": "RECOVERING",
}


def _numbered(tick: Observation, state: Balance) -> Quote:
    return tick.numbered(state.last_quote.sequence + 1 if state.last_quote else 1)


def _mark(snap: Snapshot) -> Quote | None:
    last = snap.cursor.last
    state = snap.rows[-1].state
    if last is None or (state.last_quote and last == state.last_quote.observation()):
        return state.last_quote
    return _numbered(last, state)


def _protection(profile: Profile, state: Balance, window: Window) -> tuple[Command, ...]:
    """Process a verified interval in economic order. Never synthesize a user ticket."""
    commands: list[Command] = []
    last = state.last_quote
    if last is None:
        if state.shares or state.lots:
            raise journal.IntegrityFailure("missing protected anchor")
        return ()
    day = window.through.date()
    if any(lot.due <= day for lot in state.lots):
        opened = next(s.opens_at for s in profile.sessions if s.opens_at.date() == day)
        commands.append(
            Command(
                portfolio_id=profile.portfolio_id,
                command_id=f"settle-{state.version}",
                expected_version=state.version,
                effective_at=opened,
                action=Settle(through_sequence=last.sequence),
            )
        )
    if state.stop is not None:
        for tick in window.quotes:
            if tick.bid <= state.stop:
                commands.append(
                    Command(
                        portfolio_id=profile.portfolio_id,
                        command_id=f"stop-{state.version}",
                        expected_version=state.version + len(commands),
                        effective_at=tick.observed_at,
                        action=Watch(quote=_numbered(tick, state)),
                    )
                )
                break
    return tuple(commands)


class MonitoredWorkbench(Workbench):
    book: MonitoredBook

    def __init__(
        self,
        book: MonitoredBook,
        profile: Profile,
        source: QuoteSource,
        clock: Callable[[], datetime],
    ) -> None:
        super().__init__(book, profile)
        self._clock = clock
        self._source = source
        self._writer = Lock()
        self._span = WINDOW
        self._reason: str | None = "RECOVERING"
        self._recent: deque[Bid] = deque(maxlen=RECENT_BIDS)
        self._read()

    @classmethod
    def open_feed(
        cls,
        root: Path,
        profile: Profile,
        source: QuoteSource,
        *,
        clock: Callable[[], datetime],
        seed: tuple[Command, ...] = (),
    ) -> Self:
        book = MonitoredBook.open(root, profile, seed=seed)
        return cls(book, profile, source, clock)

    def _read(self) -> Snapshot:
        snap = self.book.snapshot()
        if snap.rows[0].request != self.profile:
            raise journal.IntegrityFailure("unexpected monitored profile")
        return snap

    def _status(self, cursor: Checkpoint) -> Monitor:
        reason = self._reason
        remaining = 0
        if not reason and cursor.last:
            now = self._clock()
            try:
                session = fresh(cursor.last, self.profile, now)
                if cursor.checked_at and now < cursor.checked_at:
                    raise FeedError("FUTURE_QUOTE")
                expiry = cursor.last.observed_at + timedelta(
                    seconds=self.profile.max_quote_age_seconds
                )
                remaining = (min(expiry, session.closes_at) - now) // timedelta(milliseconds=1)
            except FeedError as error:
                reason = error.code
        if not reason and not cursor.last:
            reason = "RECOVERING"
        return Monitor(
            status=_STATUS.get(reason, "BLOCKED"),
            reason=reason,
            checked_at=cursor.checked_at,
            through=cursor.through,
            expires_in_ms=remaining,
        )

    def frame(self, at: int | None = None) -> Frame:
        if at is not None:
            return super().frame(at)
        with self._lock:
            snap = self._read()
            result = project(
                snap.rows,
                historical=False,
                monitor=self._status(snap.cursor),
                mark=_mark(snap),
                recent_bids=tuple(self._recent),
            )
            return result.model_copy(update={"at_capacity": self._reserved(snap)})

    def update(self) -> Update:
        with self._lock:
            snap = self._read()
            state = snap.rows[-1].state
            return Update(
                cursor=len(snap.rows),
                version=state.version,
                quote=_mark(snap),
                monitor=self._status(snap.cursor),
            )

    def advance(self, step: Advance) -> Receipt:
        raise Unavailable("MANUAL_CLOCK_DISABLED")

    @staticmethod
    def _reserved(snap: Snapshot) -> bool:
        # Preserve room for a pending settlement, a full stop and its settlement.
        return len(snap.rows) >= journal.MAX_RECORDS - 3

    def _current(self, snap: Snapshot) -> Quote:
        status = self._status(snap.cursor)
        if status.reason or not snap.cursor.last:
            self._reviews.clear()
            raise Unavailable(status.reason or "RECOVERING")
        if self._reserved(snap):
            raise Unavailable("JOURNAL_FULL")
        return _numbered(snap.cursor.last, snap.rows[-1].state)

    def preview(self, ticket: Ticket) -> Preview:
        with self._lock:
            snap = self._read()
            self._check(snap.rows, ticket.expected_version)
            return self._review(ticket, snap.rows[-1].state, self._current(snap), self._clock())

    def _refresh(self) -> None:
        # Network I/O is outside the read lock. A single writer serializes sweeps
        # and confirmations. Another process cannot commit over a changed cursor.
        try:
            snap = self._read()
            window = reconcile(
                self._source,
                self.profile,
                snap.cursor,
                self._clock,
                span=self._span,
                recovering=self._reason is not None,
            )
            checkpoint = Checkpoint(
                last=window.latest, through=window.through, checked_at=window.checked_at
            )
            actions = _protection(self.profile, snap.rows[-1].state, window)
            with self._lock:
                self.book.commit(snap, checkpoint, actions, self._clock)
                for tick in window.quotes[-RECENT_BIDS:]:
                    self._recent.append(Bid(at=tick.observed_at, bid=tick.bid))
                self._reason = None if window.caught_up else "RECOVERING"
                self._span = WINDOW if window.caught_up else min(WINDOW, 2 * self._span)
                if self._status(checkpoint).reason or actions:
                    self._reviews.clear()
        except Exception as error:
            # The same failure boundary protects the worker and synchronous confirmations.
            # Never put provider exception text in a frame or a response.
            with self._lock:
                self._reviews.clear()
                if isinstance(error, FeedError):
                    self._reason = error.code
                    if error.code == "HISTORY_LIMIT":
                        # Repeat the same left anchor with a nearer right boundary.
                        self._span = max(timedelta(seconds=1), self._span // 2)
                elif isinstance(error, Blocked):
                    self._reason = str(error)
                elif isinstance(error, OSError | sqlite3.Error | journal.IntegrityFailure):
                    self._reason = "JOURNAL_UNAVAILABLE"
                else:
                    self._reason = "MONITOR_FAILED"

    def poll(self) -> None:
        with self._writer:
            self._refresh()

    def confirm(self, command_id: str) -> Receipt:
        with self._writer:
            with self._lock:
                snap = self._read()
                for row in snap.rows:
                    if row.command_id == command_id and command_id.startswith("order-"):
                        return row
                self._current(snap)
                review = self._reviews.get(command_id)
                if not review or monotonic() >= review[0]:
                    raise Unavailable("REVIEW_EXPIRED")
                request = review[1]
                self._check(snap.rows, request.expected_version)
            # A missed stop takes priority even when a user beats the next poll.
            self._refresh()
            with self._lock:
                snap = self._read()
                self._check(snap.rows, request.expected_version)
                latest = self._current(snap)
                if self._reviews.pop(command_id, None) is None or monotonic() >= review[0]:
                    raise Unavailable("REVIEW_EXPIRED")
                action = request.action
                if not isinstance(action, Buy | Sell):
                    raise Unavailable("REVIEW_EXPIRED")
                reviewed = action.quote
                if (reviewed.bid, reviewed.ask) != (latest.bid, latest.ask):
                    raise Unavailable("QUOTE_CHANGED")
                # An identical spread can be reconfirmed against a newer tick.
                # Both ticks must still be fresh and displayed size must cover the fill.
                frozen = request.model_copy(
                    update={
                        "effective_at": latest.observed_at,
                        "action": action.model_copy(update={"quote": latest}),
                    }
                )
                try:
                    (row,) = self.book.commit(
                        snap, snap.cursor, (frozen,), self._clock, reviewed=reviewed.observation()
                    )
                    self._reviews.clear()
                    return row
                except (Blocked, FeedError) as error:
                    raise Unavailable(str(error)) from None

    def run(self, shutdown: Event) -> None:
        """One worker per service, including when the browser has no open tabs."""
        delay = 1
        while not shutdown.is_set():
            self.poll()
            if self._reason in (
                "RATE_LIMITED",
                "PERMISSION_DENIED",
                "AUTH_FAILED",
                "CREDENTIALS_MISSING",
            ):
                delay = 60
            elif self._reason in (None, "RECOVERING", "OUTSIDE_SESSION"):
                delay = 1
            else:
                delay = min(30, 2 * delay)
            shutdown.wait(delay)
