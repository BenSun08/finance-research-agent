"""Real disposable SQLite stores, including failures at the commit boundary."""

import json
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from decimal import Decimal as D
from hashlib import sha256

import pytest

from finance_research_agent.folio import journal
from finance_research_agent.folio.journal import Conflict, IntegrityFailure, Journal
from finance_research_agent.folio.models import Sell, Settle, Watch

from .synthetic import FRIDAY, TUESDAY, command, lifecycle, profile, quote


@pytest.fixture
def book(tmp_path):
    return Journal.create(tmp_path, profile())


def submit(book, request):
    return book.submit(request, recorded_at=request.effective_at)


def test_restart_retries_and_payload_conflict_precede_version_check(book, tmp_path):
    buy, reduce, *_ = lifecycle()
    bought = submit(book, buy)
    sold = submit(book, reduce)
    reopened = Journal(tmp_path)
    assert reopened.submit(buy, recorded_at=TUESDAY) == bought
    assert reopened.submit(reduce, recorded_at=TUESDAY) == sold
    with pytest.raises(Conflict, match="IDEMPOTENCY_CONFLICT"):
        submit(reopened, command("reduce", 2, Sell(quote=quote(2), quantity=5)))
    assert reopened.replay()[1:] == (bought, sold)


def test_rejected_request_retains_original_result_after_state_change(book):
    buy, reduce, *_ = lifecycle()
    early = submit(book, reduce)
    assert early.reason == "STALE_VERSION" and early.state.shares == 0
    submit(book, buy)
    assert submit(book, reduce) == early
    accepted = submit(book, command("new-id", 2, reduce.action))
    assert (accepted.state.version, accepted.state.shares) == (3, 6)
    assert book.replay()[1] == early


def test_two_concurrent_writers_only_one_fill(book, tmp_path):
    first = lifecycle()[0]
    second = command("also-buy", 1, first.action)
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows = list(pool.map(lambda req: submit(Journal(tmp_path), req), [first, second]))
    assert sorted(r.kind for r in rows) == ["BUY", "REJECTED"]
    history = book.replay()
    assert len(history) == 3 and history[-1].state.shares == 10
    assert history[-1].reason == "STALE_VERSION"


def test_recovered_gap_consumes_only_historical_protection_once(book, tmp_path):
    buy = lifecycle()[0]
    submit(book, buy)
    later = Watch(quote=quote(3, "105", "106"))
    gap = submit(book, command("later", 2, later))
    assert gap.reason == "QUOTE_GAP" and gap.state.stop == 95
    reopened = Journal(tmp_path)
    missing = command("recover", 2, Watch(quote=quote(2, "93", "94")))
    stopped = reopened.submit(missing, recorded_at=TUESDAY)
    assert stopped.recorded_at == TUESDAY and stopped.request.effective_at < TUESDAY
    assert (stopped.kind, stopped.fill.quantity, stopped.fill.price) == ("STOP", 10, 93)
    assert stopped.state.lots[0].due == TUESDAY.date()
    assert reopened.submit(missing, recorded_at=TUESDAY) == stopped
    latest = reopened.submit(command("resume", 3, later), recorded_at=TUESDAY)
    assert (latest.fill, latest.state.shares, latest.state.unsettled) == (None, 0, 929)
    assert sum(row.kind == "STOP" for row in book.replay()) == 1


def test_abort_between_receipt_and_head_rolls_back_and_retry_is_safe(book):
    before = book.replay()
    with closing(sqlite3.connect(book.path)) as db:
        db.execute("""CREATE TRIGGER interrupt BEFORE UPDATE ON head
                   BEGIN SELECT RAISE(ABORT, 'synthetic interruption'); END""")
        with pytest.raises(sqlite3.IntegrityError, match="synthetic interruption"):
            submit(book, lifecycle()[0])
        assert book.replay() == before
        db.execute("DROP TRIGGER interrupt")
    result = submit(book, lifecycle()[0])
    assert book.replay() == (*before, result)


def test_sqlite_page_exhaustion_cannot_leave_a_partial_fill(book, monkeypatch):
    # Exhaust SQLite's own page limit inside the head update without filling the host disk.
    before = book.replay()
    connect = sqlite3.connect
    with closing(connect(book.path)) as db, db:
        db.execute("CREATE TABLE padding (data BLOB)")
        db.execute("""CREATE TRIGGER consume_page BEFORE UPDATE ON head
                    BEGIN INSERT INTO padding VALUES (zeroblob(131072)); END""")

    def limited(*args, **kwargs):
        connection = connect(*args, **kwargs)
        pages = connection.execute("PRAGMA page_count").fetchone()[0]
        connection.execute(f"PRAGMA max_page_count = {pages}")
        return connection

    buy = lifecycle()[0]
    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", limited)
        with pytest.raises(sqlite3.OperationalError) as failure:
            submit(book, buy)
        assert failure.value.sqlite_errorcode == sqlite3.SQLITE_FULL
    with closing(connect(book.path)) as db, db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        db.execute("DROP TRIGGER consume_page")
    assert book.replay() == before
    result = submit(book, buy)
    assert book.replay() == (*before, result)


def test_recover_missing_stop_before_settlement_can_advance_the_clock(book):
    for step in lifecycle()[:2]:
        submit(book, step)
    # The frozen tape has three quotes before the Tuesday transfer. Friday's last
    # tick was missed during downtime and would have closed the residual stake.
    later = Watch(quote=quote(4, "105", "106", at=TUESDAY))
    gap = submit(book, command("later", 3, later))
    assert gap.reason == "QUOTE_GAP"
    transfer = Settle(through_sequence=3)
    blocked = submit(book, command("too-soon", 3, transfer, at=TUESDAY))
    assert blocked.reason == "QUOTE_GAP" and blocked.state == gap.state
    missed = command("missed", 3, Watch(quote=quote(3, "94", "94.01")))
    stopped = book.submit(missed, recorded_at=TUESDAY)
    assert stopped.kind == "STOP" and stopped.fill.quantity == 6
    paid = submit(book, command("pay", 4, transfer, at=TUESDAY))
    assert [lot.amount for lot in paid.released] == [407, 563]
    assert (paid.state.settled, paid.state.unsettled, paid.state.shares) == (1969, 0, 0)
    resumed = submit(book, command("resume", 5, later))
    assert resumed.fill is None and book.replay()[-1].state.equity == 1969


@pytest.mark.parametrize(
    "damage",
    [
        "UPDATE records SET body = x'00' WHERE seq = 1",
        "UPDATE records SET digest = 'bad' WHERE seq = 2",
        "UPDATE records SET command_id = 'different' WHERE seq = 2",
        "DELETE FROM records WHERE seq = 2",
        "DELETE FROM records WHERE seq = 3",
        "UPDATE head SET digest = 'bad'",
        "DELETE FROM head",
    ],
)
def test_corrupt_history_blocks_replay_and_new_mutations(book, damage):
    for step in lifecycle()[:2]:
        submit(book, step)
    with closing(sqlite3.connect(book.path)) as db, db:
        db.execute("PRAGMA foreign_keys = OFF")
        db.execute(damage)
    original = book.path.read_bytes()
    with pytest.raises(IntegrityFailure):
        book.replay()
    with pytest.raises(IntegrityFailure):
        submit(book, lifecycle()[2])
    assert book.path.read_bytes() == original


def test_read_only_replay_does_not_create_or_overwrite_a_book(book, tmp_path):
    with pytest.raises(FileExistsError):
        Journal.create(tmp_path, profile(capital=D("5")))
    with pytest.raises(FileNotFoundError):
        Journal(tmp_path / "absent").replay()
    before = book.path.read_bytes()
    assert book.replay()[0].state.settled == 2000
    assert book.path.read_bytes() == before
    assert book.path.stat().st_mode & 0o077 == 0
    assert not (tmp_path / "absent").exists()


def test_wrong_portfolio_and_invalid_recorded_time_are_never_written(book):
    original = book.replay()
    buy = lifecycle()[0]
    with pytest.raises(ValueError):
        submit(book, buy.model_copy(update={"portfolio_id": "other"}))
    with pytest.raises(ValueError):
        book.submit(buy, recorded_at=FRIDAY - timedelta(seconds=1))
    with pytest.raises(ValueError):
        book.submit(buy, recorded_at=FRIDAY.replace(tzinfo=None))
    assert book.replay() == original


@pytest.mark.parametrize("phase", ["before", "after"])
def test_process_loss_at_commit_boundary(book, phase):
    # Only the disposable writer exits abruptly. The parent has no open connection.
    writer = """
import os, sys
from pathlib import Path
from finance_research_agent.folio import journal
from tests.folio.synthetic import lifecycle

append = journal._append
def interrupt(*args):
    append(*args)
    os._exit(31)

if sys.argv[2] == "before":
    journal._append = interrupt
buy = lifecycle()[0]
journal.Journal(Path(sys.argv[1])).submit(buy, recorded_at=buy.effective_at)
os._exit(32)
"""
    child = subprocess.run([sys.executable, "-c", writer, str(book.root), phase], timeout=30)
    assert child.returncode == (31 if phase == "before" else 32)
    assert len(book.replay()) == (1 if phase == "before" else 2)
    buy = lifecycle()[0]
    receipt = submit(book, buy)
    assert len(book.replay()) == 2 and receipt.state.shares == 10


@pytest.mark.parametrize("change", ["effect", "unsupported", "refund"])
def test_replay_recomputes_the_effect_even_if_the_stored_checksum_matches(book, change):
    submit(book, lifecycle()[0])
    with closing(sqlite3.connect(book.path)) as db, db:
        (genesis, previous), (body, _) = db.execute(
            "SELECT body, digest FROM records ORDER BY seq"
        ).fetchall()
        data = json.loads(body)
        if change == "effect":
            data["state"]["settled"] = "999.01"
        elif change == "unsupported":
            data["request"]["action"]["kind"] = "NEW_KIND"
        else:
            data = json.loads(genesis)
        body = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
        digest = sha256(previous + body).digest()
        db.execute("UPDATE records SET body = ?, digest = ? WHERE seq = 2", (body, digest))
        db.execute("UPDATE head SET digest = ?", (digest,))
    with pytest.raises(IntegrityFailure):
        book.replay()
    with pytest.raises(IntegrityFailure):
        submit(book, lifecycle()[1])


def test_capacity_never_prevents_retrieving_an_existing_receipt(book, monkeypatch):
    monkeypatch.setattr(journal, "MAX_RECORDS", 2)
    buy, reduce, *_ = lifecycle()
    bought = submit(book, buy)
    with pytest.raises(ValueError, match="capacity"):
        submit(book, reduce)
    assert submit(book, buy) == bought
    assert book.replay()[-1] == bought


def test_refuse_shared_directories_symlinks_and_unexpected_journal_mode(book, tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o755)
    with pytest.raises(PermissionError):
        Journal.create(shared, profile())
    other = tmp_path / "other"
    other.mkdir(mode=0o700)
    alias = Journal(other)
    alias.path.symlink_to(book.path)
    with pytest.raises(PermissionError):
        alias.replay()
    with closing(sqlite3.connect(book.path)) as db:
        db.execute("PRAGMA journal_mode=WAL")
    with pytest.raises(IntegrityFailure):
        submit(book, lifecycle()[0])
