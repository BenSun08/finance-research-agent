"""A quote checkpoint and its economic effects share one SQLite commit."""

import os
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Self

from finance_research_agent.domain.types import canonical_bytes, utc_datetime

from . import journal
from .journal import IntegrityFailure, Journal, _append, _rebuild
from .ledger import apply
from .models import Balance, Buy, Command, Observation, Profile, Receipt, Sell, timestamp
from .quotes import Checkpoint, fresh


class Blocked(ValueError):
    """A stable rejection. The entire monitored write rolls back."""


@dataclass(frozen=True)
class Snapshot:
    rows: tuple[Receipt, ...]
    cursor: Checkpoint
    started_at: datetime
    digest: bytes


def _save(db: sqlite3.Connection, head: bytes, cursor: Checkpoint, started_at: datetime) -> None:
    body = canonical_bytes(cursor)
    start = started_at.isoformat()
    digest = sha256(head + start.encode() + body).digest()
    db.execute(
        """INSERT INTO monitoring VALUES (1, ?, ?, ?) ON CONFLICT(id)
           DO UPDATE SET body=excluded.body, digest=excluded.digest""",
        (start, body, digest),
    )


def _snapshot(db: sqlite3.Connection) -> Snapshot:
    profile, rows, head = _rebuild(db)
    try:
        entry = db.execute("SELECT started_at, body, digest FROM monitoring WHERE id=1").fetchone()
        if not entry:
            raise IntegrityFailure("missing checkpoint")
        start, body, digest = entry
        if (
            not isinstance(start, str)
            or not isinstance(body, bytes)
            or (sha256(head + start.encode() + body).digest() != digest)
        ):
            raise IntegrityFailure("checkpoint digest mismatch")
        started = utc_datetime(datetime.fromisoformat(start))
        cursor = Checkpoint.model_validate_json(body)
        anchor = rows[-1].state.last_quote
        last = cursor.last
        if (
            (last is None) != (cursor.through is None)
            or (cursor.checked_at and not last)
            or (anchor and (not last or last.stamp < anchor.stamp))
            or (
                last
                and (last.source != profile.source or last.instrument_id != profile.instrument_id)
            )
            or (last and cursor.through and last.observed_at > cursor.through)
            or (cursor.checked_at and cursor.through and cursor.through > cursor.checked_at)
            or (cursor.checked_at and last and last.stamp > timestamp(cursor.checked_at))
        ):
            raise IntegrityFailure("invalid checkpoint boundary")
        return Snapshot(rows, cursor, started, digest)
    except (sqlite3.DatabaseError, ValueError) as error:
        raise IntegrityFailure("unreadable quote checkpoint") from error


class MonitoredBook(Journal):
    """The 256 receipt slots are for actions, never individual provider ticks."""

    @classmethod
    def open(cls, root: Path, profile: Profile, *, seed: tuple[Command, ...] = ()) -> Self:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        book = cls(root)
        if not book.path.exists():
            if any(
                os.path.lexists(f"{book.path}{suffix}") for suffix in ("-journal", "-wal", "-shm")
            ):
                raise IntegrityFailure("missing monitored book with remaining SQLite files")
            return cls.create(root, profile, seed=seed)
        # A crash mid-transaction may leave a hot rollback journal. SQLite
        # must undo that write before ordinary read-only snapshots can verify.
        with book._transaction(write=True) as db:
            if _snapshot(db).rows[0].request != profile:
                raise IntegrityFailure("unexpected monitored profile")
        return book

    @property
    def path(self) -> Path:
        return self.root / "folio-monitor-v1.sqlite3"

    def _initialize(self, db: sqlite3.Connection, digest: bytes, state: Balance) -> None:
        db.execute("""CREATE TABLE monitoring (
            id INTEGER PRIMARY KEY CHECK (id = 1), started_at TEXT NOT NULL,
            body BLOB NOT NULL, digest BLOB NOT NULL)""")
        last = state.last_quote.observation() if state.last_quote else None
        cursor = Checkpoint(last=last, through=last.observed_at if last else None, checked_at=None)
        _save(db, digest, cursor, datetime.now(UTC))

    def snapshot(self) -> Snapshot:
        with self._transaction(write=False) as db:
            return _snapshot(db)

    def replay(self) -> tuple[Receipt, ...]:
        return self.snapshot().rows

    def submit(self, request: Command, *, recorded_at: datetime) -> Receipt:
        raise Blocked("MONITOR_REQUIRED")

    def commit(
        self,
        before: Snapshot,
        cursor: Checkpoint,
        commands: tuple[Command, ...],
        clock: Callable[[], datetime],
        *,
        reviewed: Observation | None = None,
    ) -> tuple[Receipt, ...]:
        with self._transaction(write=True) as db:
            current = _snapshot(db)
            if current.digest != before.digest:
                raise Blocked("STALE_VERSION")
            profile = current.rows[0].request
            if isinstance(profile, Command):
                raise IntegrityFailure("missing funding")
            if len(current.rows) + len(commands) > journal.MAX_RECORDS:
                raise Blocked("JOURNAL_FULL")
            # Re-check trusted time after waiting for SQLite and replaying its prefix.
            now = utc_datetime(clock())
            if (
                not cursor.checked_at
                or not cursor.through
                or not cursor.last
                or now < cursor.checked_at
                or cursor.through > cursor.checked_at
                or cursor.last.stamp > timestamp(cursor.checked_at)
                or (current.cursor.checked_at and cursor.checked_at < current.cursor.checked_at)
            ):
                raise Blocked("FUTURE_QUOTE")
            if (
                (current.cursor.through and cursor.through < current.cursor.through)
                or (current.cursor.last and cursor.last.stamp < current.cursor.last.stamp)
                or cursor.last.observed_at > cursor.through
                or cursor.last.source != profile.source
                or cursor.last.instrument_id != profile.instrument_id
            ):
                raise Blocked("HISTORY_CONFLICT")
            state = current.rows[-1].state
            head = db.execute("SELECT digest FROM head WHERE id=1").fetchone()[0]
            effects = []
            for index, command in enumerate(commands, len(current.rows) + 1):
                action = command.action
                if isinstance(action, Buy | Sell):
                    if reviewed is None or action.quote.observation() != current.cursor.last:
                        raise Blocked("REVIEW_EXPIRED")
                    fresh(reviewed, profile, now)
                row = apply(profile, state, command, recorded_at=now)
                if row.reason:
                    raise Blocked(row.reason)
                head = _append(db, index, head, row)
                state = row.state
                effects.append(row)
            _save(db, head, cursor, current.started_at)
            return tuple(effects)
