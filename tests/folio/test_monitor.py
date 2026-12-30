"""Service-side quotes, recovery and confirmed protection on isolated paper books."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from decimal import Decimal as D
from threading import Event

import pytest

from finance_research_agent.folio import journal
from finance_research_agent.folio.models import Session
from finance_research_agent.folio.monitored_book import Blocked
from finance_research_agent.folio.workbench import Advance, Ticket, Unavailable

from .market import OPEN, Market, buy, open_desk, policy


def test_quote_freshness_rechecked_at_preview_confirmation_and_without_ledger_changes(tmp_path):
    market = Market()
    desk = open_desk(tmp_path, market)
    with pytest.raises(Unavailable):
        buy(desk)
    desk.poll()
    preview = buy(desk)
    assert preview.total == 601
    market.now += timedelta(seconds=5)
    assert desk.frame().quote_status == "CURRENT"
    market.now += timedelta(microseconds=1)
    assert desk.frame().quote_status == "STALE"
    with pytest.raises(Unavailable, match="STALE_QUOTE"):
        buy(desk)
    with pytest.raises(Unavailable, match="STALE_QUOTE"):
        desk.confirm(preview.command_id)
    assert len(desk.book.replay()) == 1


def test_restart_reconciles_dip_before_rebound_once_without_browser_or_clock_step(tmp_path):
    market = Market()
    desk = open_desk(tmp_path, market)
    desk.poll()
    review = buy(desk)
    assert desk.confirm(review.command_id).fill.price == 100
    before = desk.frame()
    market.online = False
    desk.poll()
    assert desk.frame().monitor.status == "DISCONNECTED"
    with pytest.raises(Unavailable):
        buy(desk)
    missed = market.push("94")
    market.push("92")
    market.push("104", seconds=15)
    market.online = True
    desk = open_desk(tmp_path, market)
    assert desk.frame().monitor.status == "RECOVERING"
    desk.poll()
    assert desk.frame().monitor.status == "CURRENT"
    assert desk.frame().account.last_quote.bid == 104
    assert desk.frame().account.shares == 0
    assert desk.frame().account.unsettled == 563
    assert desk.frame(at=before.cursor).account == before.account
    assert desk.confirm(review.command_id).kind == "BUY"
    desk.poll()
    rows = open_desk(tmp_path, market).book.replay()
    (stop,) = [r for r in rows if r.kind == "STOP"]
    assert (stop.fill.quantity, stop.fill.price) == (6, 94)
    assert stop.request.effective_at == missed.observed_at < stop.recorded_at == market.now


def sell(desk, quantity=2):
    return desk.preview(
        Ticket(expected_version=desk.update().version, side="SELL", quantity=quantity)
    )


def holding(root, market, **changes):
    desk = open_desk(root, market, **changes)
    desk.poll()
    desk.confirm(buy(desk).command_id)
    return desk


def test_manual_reduction_uses_bid_and_protects_only_the_remaining_position(tmp_path):
    market = Market()
    desk = holding(tmp_path, market)
    market.push("103.55")
    desk.poll()
    ticket = sell(desk)
    assert ticket.total == D("206.10")
    tick = market.push("103.55")
    row = desk.confirm(ticket.command_id)
    assert row.request.action.quote.observation() == tick
    assert row.fill.price == D("103.55") and row.state.stop == 95 and row.state.shares == 4
    market.push("95")
    desk.poll()
    last = desk.frame().event
    assert last.kind == "STOP" and last.fill.quantity == 4 and last.fill.reference == 95
    assert last.state.stop is None and last.state.lots[0].source_id == ticket.command_id


@pytest.mark.parametrize(
    "new_price,size,seconds,reason",
    [
        ("101", 10, 1, "QUOTE_CHANGED"),
        ("99.99", 4, 1, "INSUFFICIENT_SIZE"),
        ("99.99", 10, 6, "STALE_QUOTE"),
    ],
)
def test_confirmation_rechecks_original_quote_size_and_spread_and_consumes_failed_review(
    tmp_path, new_price, size, seconds, reason
):
    market = Market()
    desk = open_desk(tmp_path, market)
    desk.poll()
    review = buy(desk)
    market.push(new_price, size=size, seconds=seconds)
    desk.poll()
    with pytest.raises(Unavailable, match=reason):
        desk.confirm(review.command_id)
    market.push("99.99")
    desk.poll()
    with pytest.raises(Unavailable, match="REVIEW_EXPIRED"):
        desk.confirm(review.command_id)
    assert len(desk.book.replay()) == 1


def test_disconnect_invalidates_reviews_and_retry_is_read_only(tmp_path):
    market = Market()
    desk = open_desk(tmp_path, market)
    desk.poll()
    review = buy(desk)
    receipt = desk.confirm(review.command_id)
    other = sell(desk)
    market.online = False
    desk.poll()
    assert desk.confirm(review.command_id) == receipt
    market.online = True
    desk.poll()
    with pytest.raises(Unavailable, match="REVIEW_EXPIRED"):
        desk.confirm(other.command_id)
    assert desk.frame().account.shares == 6


def test_unobserved_stop_preempts_manual_sale_even_before_next_worker_poll(tmp_path):
    market = Market()
    desk = holding(tmp_path, market)
    order = sell(desk)
    market.push("93")
    market.push("99.99")
    with pytest.raises(Unavailable, match="STALE_VERSION"):
        desk.confirm(order.command_id)
    rows = desk.book.replay()
    assert [r.kind for r in rows] == ["FUND", "BUY", "STOP"]
    assert rows[-1].fill.price == 93
    assert rows[-1].recorded_at > rows[-1].request.effective_at


def test_stale_price_cannot_trade_but_verified_prior_stop_still_applies(tmp_path):
    market = Market()
    desk = holding(tmp_path, market)
    market.push("94")
    market.now += timedelta(minutes=1)
    desk.poll()
    assert desk.frame().event.kind == "STOP"
    assert desk.frame().monitor.status == "STALE"
    with pytest.raises(Unavailable, match="STALE_QUOTE"):
        buy(desk)


def test_insufficient_bid_at_first_touch_does_not_skip_to_better_liquidity(tmp_path):
    market = Market()
    desk = holding(tmp_path, market)
    before = desk.book.snapshot()
    market.push("94", size=5)
    market.push("91", size=100)
    market.push("110", size=100)
    for _ in range(2):
        desk.poll()
        assert desk.frame().monitor.reason == "INSUFFICIENT_SIZE"
        assert desk.book.snapshot() == before
        with pytest.raises(Unavailable, match="INSUFFICIENT_SIZE"):
            sell(desk)


def test_no_advance_no_legacy_external_book_no_injecting_seed_or_unreviewed_order(tmp_path):
    market = Market()
    desk = open_desk(tmp_path, market)
    desk.poll()
    request = buy(desk).event.request
    step = Advance(command_id="step-" + "2" * 32, expected_version=1)
    with pytest.raises(Unavailable, match="MANUAL_CLOCK_DISABLED"):
        desk.advance(step)
    with pytest.raises(Blocked, match="MONITOR_REQUIRED"):
        desk.book.submit(request, recorded_at=market.now)
    with pytest.raises(ValueError, match="unseeded"):
        journal.Journal.create(tmp_path, policy())
    with pytest.raises(ValueError, match="unseeded"):
        desk.book.create(tmp_path, policy(), seed=(request,))
    snap = desk.book.snapshot()
    with pytest.raises(Blocked, match="REVIEW_EXPIRED"):
        desk.book.commit(snap, snap.cursor, (request,), lambda: market.now)
    with pytest.raises(journal.IntegrityFailure):
        open_desk(tmp_path, market, capital=D("2200.00"))


def test_reconciliation_rolls_back_stop_and_checkpoint_as_one_write(tmp_path):
    market = Market()
    desk = holding(tmp_path, market)
    before = desk.book.snapshot()
    market.push("90")
    with closing(sqlite3.connect(desk.book.path)) as db:
        db.execute("""CREATE TRIGGER broken BEFORE UPDATE ON monitoring BEGIN
            SELECT RAISE(ABORT, 'simulated disk failure'); END""")
        desk.poll()
        assert desk.frame().monitor.reason == "JOURNAL_UNAVAILABLE"
        assert desk.book.snapshot() == before
        db.execute("DROP TRIGGER broken")
    reopened = open_desk(tmp_path, market)
    reopened.poll()
    reopened.poll()
    assert [r.kind for r in reopened.book.replay()] == ["FUND", "BUY", "STOP"]


@pytest.mark.parametrize(
    "damage",
    [
        "DELETE FROM monitoring",
        "UPDATE monitoring SET body=x'7b7d'",
        "UPDATE monitoring SET started_at='2026-01-01'",
        "UPDATE monitoring SET digest=x'0000'",
    ],
)
def test_corrupt_checkpoint_is_never_silently_reset(tmp_path, damage):
    market = Market()
    desk = holding(tmp_path, market)
    with closing(sqlite3.connect(desk.book.path)) as db, db:
        db.execute(damage)
    with pytest.raises(journal.IntegrityFailure):
        open_desk(tmp_path, market)
    with pytest.raises(journal.IntegrityFailure):
        desk.frame()


def test_competing_monitor_cannot_overwrite_changed_cursor_without_new_receipt(tmp_path):
    market = Market()
    desk = holding(tmp_path, market)
    other = open_desk(tmp_path, market)
    snap = other.book.snapshot()
    market.push("110")
    desk.poll()
    assert desk.frame().cursor == len(snap.rows)
    with pytest.raises(Blocked, match="STALE_VERSION"):
        other.book.commit(snap, snap.cursor, (), lambda: market.now)
    assert desk.frame().account.last_quote.bid == 110


def test_manual_confirmation_waits_for_pending_stop_history_without_blocking_reads(tmp_path):
    market = Market()
    desk = holding(tmp_path, market)
    review = sell(desk)
    market.push("93")
    started = Event()
    resume = Event()
    history = market.history

    def slow_history(*args, **kwargs):
        started.set()
        assert resume.wait(5)
        return history(*args, **kwargs)

    market.history = slow_history
    with ThreadPoolExecutor(max_workers=2) as pool:
        refresh = pool.submit(desk.poll)
        assert started.wait(5)
        confirmation = pool.submit(desk.confirm, review.command_id)
        try:
            assert desk.frame().account.shares == 6
            assert not confirmation.done()
        finally:
            resume.set()
        refresh.result(timeout=5)
        with pytest.raises(Unavailable):
            confirmation.result(timeout=5)
    assert [r.kind for r in desk.book.replay()] == ["FUND", "BUY", "STOP"]


def test_clock_rollback_during_pending_history_preserves_previous_recoverable_checkpoint(tmp_path):
    market = Market()
    desk = holding(tmp_path, market)
    before = desk.book.snapshot()
    market.push("97")
    history = market.history

    def rewind(*args, **kwargs):
        page = history(*args, **kwargs)
        market.now -= timedelta(seconds=2)
        return page

    market.history = rewind
    desk.poll()
    assert desk.book.snapshot() == before
    assert desk.frame().monitor.reason == "FUTURE_QUOTE"


def test_provider_unexpected_failure_never_enables_old_quote_or_leaks_error_text(tmp_path):
    market = Market()
    desk = holding(tmp_path, market)
    preview = sell(desk)

    def failure(*args, **kwargs):
        raise RuntimeError("private failure detail")

    market.history = failure
    with pytest.raises(Unavailable, match="MONITOR_FAILED"):
        desk.confirm(preview.command_id)
    assert desk.update().monitor.reason == "MONITOR_FAILED"
    assert "private" not in desk.frame().model_dump_json()
    assert desk.frame().account.shares == 6


def test_close_exclusive_even_with_fresh_extended_hours_data_and_next_open_settlement(tmp_path):
    market = Market()
    close = OPEN + timedelta(hours=6, minutes=30)
    tomorrow = OPEN + timedelta(days=1)
    sessions = (
        Session(opens_at=OPEN, closes_at=close),
        Session(opens_at=tomorrow, closes_at=tomorrow + timedelta(hours=6, minutes=30)),
    )
    dates = tuple((OPEN + timedelta(days=i)).date() for i in range(3))
    market.now = close - timedelta(seconds=3)
    market.push("99.99")
    desk = holding(tmp_path, market, sessions=sessions, settlement_dates=dates)
    assert desk.update().monitor.expires_in_ms == 2000
    market.push("94", seconds=1.999999, nanos=999)
    market.now = close
    market.push("89", seconds=0)
    desk.poll()
    assert desk.update().monitor.status == "RECOVERING"
    assert desk.frame().event.fill.price == 94
    assert desk.frame().monitor.through == close
    desk.poll()
    assert desk.update().monitor.status == "OUTSIDE_SESSION"
    with pytest.raises(Unavailable, match="OUTSIDE_SESSION"):
        buy(desk)
    market.now = tomorrow
    market.push("104")
    desk.poll()
    assert desk.update().monitor.status == "CURRENT"
    assert desk.frame().event.kind == "SETTLE"
    assert desk.frame().event.request.effective_at == tomorrow
    assert desk.frame().account.unsettled == 0
    assert desk.frame().account.settled == 1962
    assert [r.kind for r in desk.book.replay()] == ["FUND", "BUY", "STOP", "SETTLE"]


def test_downtime_swept_in_bounded_slices_before_manual_orders_resume(tmp_path):
    market = Market()
    desk = holding(tmp_path, market)
    first = market.latest().observed_at
    for seconds, price in [(121, "97"), (50, "95"), (40, "94"), (44, "103")]:
        market.push(price, seconds=seconds)
    for i in range(2):
        desk.poll()
        assert desk.update().monitor.status == "RECOVERING"
        assert desk.update().monitor.through == first + timedelta(minutes=(i + 1) * 2)
        with pytest.raises(Unavailable, match="RECOVERING"):
            buy(desk)
    desk.poll()
    assert desk.update().monitor.status == "CURRENT"
    assert [r.kind for r in desk.book.replay()] == ["FUND", "BUY", "STOP"]
    assert desk.frame().event.fill.price == 95
    assert desk.frame().account.last_quote.bid == 103


def test_nanosecond_order_and_high_volume_observations_do_not_consume_action_slots(tmp_path):
    market = Market()
    desk = holding(tmp_path, market)
    market.push("105", seconds=1, nanos=1)
    missed = market.push("95", seconds=0, nanos=2)
    market.push("92", seconds=0, nanos=3)
    for _ in range(450):
        market.push("105", seconds=0.001)
    desk.poll()
    frame = desk.frame()
    assert frame.monitor.status == "CURRENT" and frame.event.kind == "STOP"
    assert frame.event.request.action.quote.stamp == missed.stamp
    assert frame.event.fill.price == 95 and frame.account.last_quote.bid == 105
    assert len(frame.recent_bids) == 180 and frame.cursor == 3
    replay = desk.frame(at=2)
    assert replay.account.shares == 6 and replay.monitor is None
    assert not replay.recent_bids and replay.account.last_quote.bid == D("99.99")


def test_opening_gap_after_partial_sale_settles_then_stops_the_remaining_shares(tmp_path):
    market = Market()
    close = OPEN + timedelta(hours=6, minutes=30)
    tomorrow = OPEN + timedelta(days=1)
    sessions = (
        Session(opens_at=OPEN, closes_at=close),
        Session(opens_at=tomorrow, closes_at=close + timedelta(days=1)),
    )
    dates = tuple((OPEN + timedelta(days=i)).date() for i in range(3))
    market.now = close - timedelta(seconds=3)
    market.push("99.99")
    desk = holding(tmp_path, market, sessions=sessions, settlement_dates=dates)
    sale = desk.confirm(sell(desk).command_id)
    assert sale.state.unsettled == D("198.98")
    market.now = tomorrow
    market.push("94", seconds=0)
    market.push("104")
    desk.poll()
    assert desk.update().monitor.status == "RECOVERING"
    assert desk.frame().account.shares == 4
    desk.poll()
    rows = desk.book.replay()
    assert [r.kind for r in rows] == ["FUND", "BUY", "SELL", "SETTLE", "STOP"]
    assert rows[-2].request.effective_at == tomorrow == rows[-1].request.effective_at
    assert rows[-2].released == sale.state.lots
    assert rows[-1].fill.quantity == 4 and rows[-1].fill.price == 94
    assert rows[-1].state.unsettled == 375
    assert rows[-1].state.lots[0].due == dates[-1]
    assert desk.frame().monitor.status == "CURRENT"


def test_order_expires_while_waiting_to_enter_sqlite_transaction(tmp_path, monkeypatch):
    market = Market()
    desk = open_desk(tmp_path, market)
    desk.poll()
    review = buy(desk)
    commit = desk.book.commit

    def delayed_commit(*args, **kwargs):
        if kwargs.get("reviewed") is not None:
            market.now += timedelta(seconds=5, microseconds=1)
        return commit(*args, **kwargs)

    monkeypatch.setattr(type(desk.book), "commit", lambda self, *a, **kw: delayed_commit(*a, **kw))
    with pytest.raises(Unavailable, match="STALE_QUOTE"):
        desk.confirm(review.command_id)
    assert desk.frame().account.shares == 0 and desk.frame().cursor == 1
