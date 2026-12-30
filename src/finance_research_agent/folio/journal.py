"""A bounded append-only SQLite ledger for local simulations."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from stat import S_ISREG
from typing import Self

from finance_research_agent.domain.types import canonical_bytes

from .ledger import apply, fund
from .models import Balance, Command, Profile, Receipt

# The proof verifies the complete prefix under the writer lock. Bound that work.
MAX_RECORDS = 256


class IntegrityFailure(ValueError):
    """The stored inputs, effects and head could not be reconciled."""


class Conflict(ValueError):
    """A request used an existing ID with different content."""


def _append(db: sqlite3.Connection, seq: int, previous: bytes, receipt: Receipt) -> bytes:
    if seq > MAX_RECORDS:
        raise ValueError("journal capacity reached")
    body = canonical_bytes(receipt)
    digest = sha256(previous + body).digest()
    db.execute("INSERT INTO records VALUES (?, ?, ?, ?)", (seq, receipt.command_id, body, digest))
    db.execute(
        """INSERT INTO head VALUES (1, ?, ?) ON CONFLICT(id)
           DO UPDATE SET seq = excluded.seq, digest = excluded.digest""",
        (seq, digest),
    )
    return digest


def _rebuild(db: sqlite3.Connection) -> tuple[Profile, tuple[Receipt, ...], bytes]:
    """Re-run each stored request from funding, checking even rejected outcomes."""
    history: list[Receipt] = []
    previous = b""
    profile = None
    try:
        rows = db.execute("SELECT seq, command_id, body, digest FROM records ORDER BY seq")
        for seq, key, body, digest in rows:
            if seq != len(history) + 1 or seq > MAX_RECORDS or not isinstance(body, bytes):
                raise IntegrityFailure("invalid journal sequence or body")
            if sha256(previous + body).digest() != digest:
                raise IntegrityFailure("journal digest mismatch")
            saved = Receipt.model_validate_json(body)
            if not history and isinstance(saved.request, Profile):
                profile = saved.request
                rebuilt = fund(profile)
            elif profile is not None and isinstance(saved.request, Command):
                rebuilt = apply(
                    profile, history[-1].state, saved.request, recorded_at=saved.recorded_at
                )
            else:
                raise IntegrityFailure("expected exactly one initial funding")
            if key != rebuilt.command_id or canonical_bytes(rebuilt) != body:
                raise IntegrityFailure("replayed effect mismatch")
            history.append(rebuilt)
            previous = digest
        head = db.execute("SELECT seq, digest FROM head WHERE id = 1").fetchone()
        if profile is None or head != (len(history), previous):
            raise IntegrityFailure("journal head mismatch")
        return profile, tuple(history), previous
    except IntegrityFailure:
        raise
    except (ValueError, sqlite3.DatabaseError) as error:
        raise IntegrityFailure("unreadable journal") from error


@dataclass(frozen=True)
class Journal:
    """One book per trusted private directory. Only create() can initialize it."""

    root: Path

    @property
    def path(self) -> Path:
        return self.root / "folio-synthetic-v1.sqlite3"

    def _check_root(self) -> None:
        info = self.root.stat()
        if self.root.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError("expected an owner-only directory")

    def _initialize(self, db: sqlite3.Connection, digest: bytes, state: Balance) -> None:
        """A monitored book also binds its initial quote cursor to this head."""

    @contextmanager
    def _transaction(self, *, write: bool) -> Iterator[sqlite3.Connection]:
        self._check_root()
        info = self.path.lstat()
        if (
            not S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise PermissionError("expected a private regular SQLite file")
        uri = self.path.absolute().as_uri() + ("?mode=rw" if write else "?mode=ro")
        with closing(sqlite3.connect(uri, uri=True, timeout=2, isolation_level=None)) as db:
            db.execute("PRAGMA foreign_keys = ON")
            if write:
                db.execute("PRAGMA synchronous = FULL")
                if db.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                    raise IntegrityFailure("expected a rollback journal")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            # Closing an uncommitted connection rolls back both inserts on failure.
            yield db
            db.execute("COMMIT")

    @classmethod
    def create(cls, root: Path, profile: Profile, *, seed: tuple[Command, ...] = ()) -> Self:
        """Commit funding and an optional bounded synthetic tape in one transaction."""
        profile = Profile.model_validate(profile)
        if profile.source != "SYNTHETIC" and (seed or cls is Journal):
            raise ValueError("external observations require an unseeded monitored book")
        initial = fund(profile)
        book = cls(root)
        book._check_root()
        book.path.touch(mode=0o600, exist_ok=False)
        with book._transaction(write=True) as db:
            db.execute("""CREATE TABLE records (
                seq INTEGER PRIMARY KEY, command_id TEXT NOT NULL UNIQUE,
                body BLOB NOT NULL, digest BLOB NOT NULL)""")
            db.execute("""CREATE TABLE head (
                id INTEGER PRIMARY KEY CHECK (id = 1), seq INTEGER NOT NULL REFERENCES records(seq),
                digest BLOB NOT NULL)""")
            digest = _append(db, 1, b"", initial)
            state = initial.state
            for seq, command in enumerate(seed, start=2):
                request = Command.model_validate(command)
                row = apply(profile, state, request, recorded_at=request.effective_at)
                if row.reason is not None:
                    raise ValueError(f"invalid synthetic seed: {row.reason}")
                digest = _append(db, seq, digest, row)
                state = row.state
            book._initialize(db, digest, state)
        return book

    def replay(self) -> tuple[Receipt, ...]:
        with self._transaction(write=False) as db:
            return _rebuild(db)[1]

    def submit(self, request: Command, *, recorded_at: datetime) -> Receipt:
        request = Command.model_validate(request)
        with self._transaction(write=True) as db:
            profile, history, digest = _rebuild(db)
            for prior in history:
                if prior.command_id == request.command_id:
                    if canonical_bytes(request) != canonical_bytes(prior.request):
                        raise Conflict("IDEMPOTENCY_CONFLICT")
                    return prior
            result = apply(profile, history[-1].state, request, recorded_at=recorded_at)
            _append(db, len(history) + 1, digest, result)
            return result
