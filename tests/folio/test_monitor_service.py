"""The service owns quotes and stops, never a browser or provider-controlled clock."""

import sys
from datetime import timedelta
from threading import Event

import pytest
from fastapi.testclient import TestClient

from finance_research_agent.domain.types import canonical_bytes
from finance_research_agent.folio import drill, journal, server, tape
from finance_research_agent.folio.quotes import FeedError
from finance_research_agent.folio.workbench import Unavailable, Workbench

from .market import Market, buy, open_desk

ORIGIN = "http://127.0.0.1:8765"
POST = {"origin": ORIGIN, "x-folio-request": "1"}


def test_worker_starts_before_first_browser_request_and_replay_remains_isolated(
    tmp_path, monkeypatch
):
    assets = tmp_path / "web"
    (assets / "assets").mkdir(parents=True)
    (assets / "index.html").write_text("test")
    market = Market()
    desk = open_desk(tmp_path / "private", market)
    desk.poll()
    desk.confirm(buy(desk).command_id)
    market.push("92")
    market.push("98")
    done = Event()
    stopped = Event()
    poll = desk.poll
    run = desk.run

    def refresh():
        poll()
        done.set()

    def worker(stop):
        run(stop)
        stopped.set()

    monkeypatch.setattr(desk, "poll", refresh)
    monkeypatch.setattr(desk, "run", worker)
    app = server.create_app(desk, assets=assets, port=8765)
    with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 3210)) as client:
        assert done.wait(5)
        assert desk.book.replay()[-1].kind == "STOP"
        assert client.get("/api/frame").status_code == 403
        assert client.get("/").is_success
        with client.websocket_connect(
            "ws://127.0.0.1:8765/api/updates", headers={"origin": ORIGIN}
        ) as channel:
            update = channel.receive_json()
            assert update["monitor"]["status"] == "CURRENT" and update["cursor"] == 3
            assert update["quote"]["source"] == "ALPACA_IEX"
            assert update["quote"]["sizes"] == {"unit": "SHARES", "bid": 100, "ask": 100}
        now = client.get("/api/frame").json()
        assert now["account"]["shares"] == 0 and now["next_step"] is None
        assert now["change"] is None
        prior = client.get("/api/frame?at=2").json()
        assert prior["account"]["shares"] == 6 and prior["monitor"] is None
        assert not prior["recent_bids"]
        step = {"command_id": "step-" + "1" * 32, "expected_version": 3}
        assert client.post("/api/advance", json=step, headers=POST).json() == {
            "detail": "MANUAL_CLOCK_DISABLED"
        }
        buy_request = {"side": "BUY", "quantity": 1, "stop": "91", "expected_version": 3}
        for field in ("quote", "source", "timestamp", "recorded_at", "monitor", "confidence"):
            response = client.post("/api/preview", json=buy_request | {field: "x"}, headers=POST)
            assert response.status_code == 422
        market.now += timedelta(seconds=6)
        stale = client.post("/api/preview", json=buy_request, headers=POST)
        assert stale.status_code == 409 and stale.json()["detail"] == "STALE_QUOTE"
    assert stopped.is_set()


def test_worker_reconnects_with_bounded_backoff_prioritizes_missed_bid_and_resets(tmp_path):
    market = Market()
    desk = open_desk(tmp_path, market)
    desk.poll()
    desk.confirm(buy(desk).command_id)
    market.push("92")
    market.push("100")
    latest = market.latest
    delays = []

    def retry():
        if len(delays) < 6:
            raise FeedError("DISCONNECTED")
        if len(delays) == 6:
            raise FeedError("RATE_LIMITED")
        return latest()

    market.latest = retry

    class Shutdown:
        def is_set(self):
            return len(delays) >= 8

        def wait(self, seconds):
            delays.append(seconds)
            if len(delays) < 8:
                assert desk.frame().account.shares == 6
                with pytest.raises(Unavailable):
                    buy(desk)

    desk.run(Shutdown())
    assert delays == [2, 4, 8, 16, 30, 30, 60, 1]
    assert desk.frame().event.fill.price == 92


def test_protective_capacity_reserved_before_manual_tickets(tmp_path, monkeypatch):
    market = Market()
    desk = open_desk(tmp_path, market)
    monkeypatch.setattr(journal, "MAX_RECORDS", 5)
    desk.poll()
    desk.confirm(buy(desk).command_id)
    assert desk.frame().at_capacity
    with pytest.raises(Unavailable, match="JOURNAL_FULL"):
        buy(desk)
    market.push("94")
    desk.poll()
    assert desk.frame().event.kind == "STOP"


def test_demo_options_are_mutually_exclusive_keep_p2_bytes_and_files_unchanged(
    tmp_path, monkeypatch
):
    # Replaying a P2 receipt would fail if new provider-only defaults leaked into it.
    for command in tape.seed():
        assert set(command.action.quote.model_dump(mode="json")) == {
            "source",
            "basis",
            "instrument_id",
            "observed_at",
            "bid",
            "ask",
            "sequence",
        }
        assert b'"sizes"' not in canonical_bytes(command)
        assert b'"submicro_ns"' not in canonical_bytes(command)
    monkeypatch.chdir(tmp_path)
    assets = tmp_path / "web/dist"
    (assets / "assets").mkdir(parents=True)
    (assets / "index.html").write_text("fixture")
    calls = []
    monkeypatch.setattr(server.uvicorn, "run", lambda app, **kw: calls.append(kw))
    root = tmp_path / "local-data/folio-drill"
    manual = Workbench.open(root)
    before = manual.book.path.read_bytes()
    for options in (
        ["--monitor-demo", "--iex-profile", "test"],
        ["--iex-profile", "web/dist/assets/test"],
        ["--iex-profile", "missing"],
    ):
        monkeypatch.setattr(sys, "argv", ["folio", *options])
        with pytest.raises(SystemExit, match="2"):
            server.main()
    assert not calls
    monkeypatch.setattr(sys, "argv", ["folio", "--monitor-demo"])
    server.main()
    assert len(calls) == 1 and calls[0]["host"] == "127.0.0.1"
    demo = drill.open_drill(root)
    assert demo.book.path != manual.book.path
    assert demo.book.snapshot().rows == manual.book.replay()
    assert manual.book.path.read_bytes() == before


def test_drill_recovers_downtime_from_persisted_start(tmp_path, monkeypatch):
    desk = drill.open_drill(tmp_path)
    start = desk.book.snapshot().started_at
    elapsed = [1]

    def clock(self):
        assert self.started_at == start
        return tape.START + timedelta(seconds=elapsed[0])

    monkeypatch.setattr(drill.Drill, "clock", clock)
    for n, status in ((1, "CURRENT"), (14, "STALE"), (18, "DISCONNECTED"), (25, "CURRENT")):
        elapsed[0] = n
        desk = drill.open_drill(tmp_path)
        desk.poll()
        assert desk.frame().monitor.status == status
    assert desk.frame().event.fill.price == 94 and desk.frame().account.equity == 1969
    assert desk.frame().event.request.effective_at == tape.START + timedelta(seconds=20)


def test_warm_start_recovers_interrupted_sqlite_write_before_read_only_replay(tmp_path):
    import subprocess

    market = Market()
    desk = open_desk(tmp_path, market)
    desk.poll()
    desk.confirm(buy(desk).command_id)
    before = desk.book.snapshot()
    # Force dirty pages out of a small cache and terminate the isolated writer
    # without calling rollback or close. SQLite needs write access to recover.
    interrupted = """
import os
import sqlite3
import sys
db = sqlite3.connect(sys.argv[1], isolation_level=None)
db.execute("PRAGMA synchronous=FULL")
db.execute("PRAGMA cache_size=1")
db.execute("BEGIN IMMEDIATE")
db.execute("UPDATE monitoring SET body=zeroblob(262144)")
db.execute("UPDATE records SET digest=zeroblob(512)")
os._exit(41)
"""
    child = subprocess.run([sys.executable, "-c", interrupted, str(desk.book.path)], timeout=10)
    assert child.returncode == 41
    assert desk.book.path.with_suffix(".sqlite3-journal").is_file()
    market.push("94")
    market.push("106")
    reopened = open_desk(tmp_path, market)
    assert reopened.book.snapshot() == before
    assert reopened.frame().monitor.status == "RECOVERING"
    reopened.poll()
    assert reopened.frame().event.fill.price == 94
    assert [r.kind for r in reopened.book.replay()] == ["FUND", "BUY", "STOP"]


@pytest.mark.parametrize("suffix", ["-journal", "-wal", "-shm"])
def test_orphaned_sqlite_sidecars_cannot_silently_create_a_new_book(tmp_path, suffix):
    sidecar = tmp_path / ("folio-monitor-v1.sqlite3" + suffix)
    sidecar.write_bytes(b"interrupted local write")
    with pytest.raises(journal.IntegrityFailure, match="missing monitored book"):
        open_desk(tmp_path, Market())
    assert sidecar.read_bytes() == b"interrupted local write"
    assert not (tmp_path / "folio-monitor-v1.sqlite3").exists()
