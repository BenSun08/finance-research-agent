"""Repeatable local disconnect drill. The default manual tape is untouched."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext
from pathlib import Path

from . import tape
from .models import ARITHMETIC, Observation
from .monitor import MonitoredWorkbench
from .monitored_book import MonitoredBook
from .quotes import PAGE_SIZE, FeedError, Page


class Drill:
    """Simulated exchange time advances even while the local process is stopped."""

    def __init__(self, started_at: datetime):
        self.started_at = started_at

    def clock(self) -> datetime:
        return tape.START + (datetime.now(UTC) - self.started_at)

    @staticmethod
    def _tick(second: int) -> Observation:
        # The unrecovered latest price alone would miss the one-second gap.
        cents = 9400 if second == 20 else 10200 if second < 20 else 10225 + (second // 10) % 15
        with localcontext(ARITHMETIC):
            return Observation(
                instrument_id=tape.PROFILE.instrument_id,
                observed_at=tape.START + timedelta(seconds=second),
                bid=Decimal(cents) / 100,
                ask=Decimal(cents + 1) / 100,
            )

    def _second(self) -> int:
        elapsed = (self.clock() - tape.START) // timedelta(seconds=1)
        if 17 <= elapsed < 24:
            raise FeedError("DISCONNECTED")
        return elapsed

    def latest(self) -> Observation:
        elapsed = self._second()
        return self._tick(8 if 8 < elapsed < 17 else elapsed)

    def history(
        self,
        start: str,
        end: str,
        token: str | None = None,
        *,
        descending: bool = False,
        limit: int = PAGE_SIZE,
    ) -> Page:
        now = self._second()
        first = (datetime.fromisoformat(start) - tape.START) // timedelta(seconds=1)
        last = (datetime.fromisoformat(end) - tape.START) // timedelta(seconds=1)
        ticks = tuple(self._tick(i) for i in range(first, min(now, last) + 1) if not 8 < i < 17)
        return Page((ticks[::-1] if descending else ticks)[:limit])


def open_drill(root: Path) -> MonitoredWorkbench:
    book = MonitoredBook.open(root, tape.PROFILE, seed=tape.seed())
    feed = Drill(book.snapshot().started_at)
    return MonitoredWorkbench(book, tape.PROFILE, feed, feed.clock)
