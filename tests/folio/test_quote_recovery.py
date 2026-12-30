"""A recovery result is usable only after the full same-feed interval reconciles."""

from datetime import timedelta

import pytest

from finance_research_agent.folio.quotes import MAX_PAGES, FeedError, Page
from finance_research_agent.folio.workbench import Unavailable

from .market import Market, buy, open_desk


def protected(root, market):
    desk = open_desk(root, market)
    desk.poll()
    desk.confirm(buy(desk).command_id)
    return desk


@pytest.mark.parametrize(
    "defect,reason",
    [
        ("missing-left", "HISTORY_INCOMPLETE"),
        ("missing-right", "HISTORY_INCOMPLETE"),
        ("missing-page", "HISTORY_INCOMPLETE"),
        ("upstream", "DISCONNECTED"),
        ("permission", "PERMISSION_DENIED"),
        ("token-loop", "HISTORY_INCOMPLETE"),
        ("out-of-order", "HISTORY_CONFLICT"),
        ("before-start", "HISTORY_CONFLICT"),
        ("same-nanosecond", "HISTORY_CONFLICT"),
        ("replacement", "HISTORY_INCOMPLETE"),
        ("wrong-feed", "WRONG_FEED"),
        ("wrong-symbol", "WRONG_INSTRUMENT"),
        ("future", "FUTURE_QUOTE"),
    ],
)
def test_bad_interval_after_a_trigger_never_commits_or_unlocks_early(tmp_path, defect, reason):
    market = Market()
    desk = protected(tmp_path, market)
    before = desk.book.snapshot()
    left = market.latest()
    low = market.push("94")
    second = market.push("93")
    right = market.push("105")
    original = market.history

    def broken(start, end, token=None, **kwargs):
        assert (start, end) == (left.stamp, right.stamp)
        if not token:
            return Page((low,) if defect == "missing-left" else (left, low), "more")
        if defect == "upstream":
            raise FeedError("DISCONNECTED")
        if defect == "permission":
            raise FeedError("PERMISSION_DENIED")
        if defect == "missing-page":
            return Page(())
        if defect == "token-loop":
            return Page((second, right), "more")
        if defect == "out-of-order":
            return Page((right, second))
        if defect == "before-start":
            return Page(
                (left.model_copy(update={"observed_at": left.observed_at - timedelta(seconds=1)}),)
            )
        if defect == "same-nanosecond":
            return Page((second.model_copy(update={"observed_at": low.observed_at}), right))
        if defect == "wrong-symbol":
            return Page((second.model_copy(update={"instrument_id": "QQQ"}), right))
        if defect == "wrong-feed":
            return Page((second.model_copy(update={"source": "SYNTHETIC"}), right))
        if defect == "future":
            return Page(
                (right.model_copy(update={"observed_at": market.now + timedelta(seconds=1)}),)
            )
        if defect == "replacement":
            return Page((second, low.model_copy(update={"observed_at": right.observed_at})))
        if defect == "missing-right":
            return Page((second,))
        return Page((second, right))

    market.history = broken
    desk.poll()
    assert desk.update().monitor.reason == reason
    assert desk.book.snapshot() == before
    with pytest.raises(Unavailable, match=reason):
        buy(desk)
    market.history = original
    desk = open_desk(tmp_path, market)
    desk.poll()
    assert desk.frame().event.fill.price == 94
    assert desk.update().monitor.status == "CURRENT"


def test_duplicate_page_overlap_deduplicates_exact_quotes_and_reads_short_pages_to_end(tmp_path):
    market = Market()
    desk = protected(tmp_path, market)
    left = market.latest()
    tick = market.push("94")
    right = market.push("97")
    calls = []

    def paged(start, end, token=None, **kwargs):
        calls.append(token)
        return {
            None: Page((left,), "1"),
            "1": Page((left, tick), "2"),
            "2": Page((tick, right)),
        }[token]

    market.history = paged
    desk.poll()
    assert calls == [None, "1", "2"]
    assert desk.frame().event.fill.price == 94
    assert sum(p.bid == 94 for p in desk.frame().recent_bids) == 1
    assert desk.update().monitor.through == right.observed_at


def test_unbounded_pages_are_capped_and_next_poll_subdivides_a_dense_outage(tmp_path):
    market = Market()
    desk = protected(tmp_path, market)
    before = desk.book.snapshot()
    market.push("94", seconds=25)
    market.push("101", seconds=43)
    market.push("108", seconds=75)
    original = market.history
    calls = []

    def dense(start, end, token=None, *, descending=False):
        page = original(start, end, token, descending=descending)
        if not descending and page.quotes[0] == before.cursor.last and len(page.quotes) > 2:
            calls.append(token)
            return Page(page.quotes[:1], str(len(calls)))
        return page

    market.history = dense
    desk.poll()
    assert desk.update().monitor.reason == "HISTORY_LIMIT"
    assert len(calls) == MAX_PAGES and desk.book.snapshot() == before
    desk.poll()
    assert desk.update().monitor.status == "RECOVERING"
    assert desk.frame().event.fill.price == 94
    for _ in range(3):
        desk.poll()
    assert desk.update().monitor.status == "CURRENT"
    assert len(desk.book.replay()) == 3


def test_older_or_conflicting_latest_never_moves_the_checkpoint(tmp_path):
    market = Market()
    desk = protected(tmp_path, market)
    tick = market.latest()
    before = desk.book.snapshot()
    market.push("90", seconds=0)
    desk.poll()
    assert desk.update().monitor.reason == "HISTORY_CONFLICT"
    market.quotes[-1] = tick.model_copy(
        update={"observed_at": tick.observed_at - timedelta(seconds=1)}
    )
    desk.poll()
    assert desk.update().monitor.reason == "HISTORY_CONFLICT"
    assert desk.book.snapshot() == before


def test_first_start_without_matching_history_stays_funded_only(tmp_path):
    market = Market()
    desk = open_desk(tmp_path, market)
    market.history = lambda *args, **kwargs: Page(())
    desk.poll()
    frame = desk.frame()
    assert frame.monitor.reason == "HISTORY_INCOMPLETE"
    assert frame.account.last_quote is None and frame.event.kind == "FUND"
    assert frame.monitor.through is None
    with pytest.raises(Unavailable):
        buy(desk)


def test_quote_during_inflight_request_allowed_but_future_tick_rejected(tmp_path):
    market = Market()
    desk = open_desk(tmp_path, market)
    market.latest = lambda: market.push("99.99")
    desk.poll()
    assert desk.update().monitor.status == "CURRENT"
    previous = desk.book.snapshot()
    ahead = market.push("96", nanos=100)
    market.latest = lambda: ahead
    desk.poll()
    assert desk.update().monitor.reason == "FUTURE_QUOTE"
    assert desk.book.snapshot() == previous
    market.now += timedelta(microseconds=1)
    desk.poll()
    assert desk.update().monitor.status == "CURRENT"


def test_after_disconnect_forward_and_reverse_must_agree_on_interior_even_if_both_anchors_match(
    tmp_path,
):
    market = Market()
    desk = protected(tmp_path, market)
    before = desk.book.snapshot()
    market.online = False
    desk.poll()
    market.online = True
    low = market.push("93")
    market.push("105")
    original = market.history
    observed = []

    def asymmetric(start, end, token=None, *, descending=False):
        observed.append(descending)
        page = original(start, end, token, descending=descending)
        return page if descending else Page(tuple(q for q in page.quotes if q != low))

    market.history = asymmetric
    desk.poll()
    assert desk.update().monitor.reason == "HISTORY_CONFLICT"
    assert set(observed) == {False, True}
    assert desk.book.snapshot() == before
    with pytest.raises(Unavailable, match="HISTORY_CONFLICT"):
        buy(desk)
    market.history = original
    desk.poll()
    assert desk.frame().account.shares == 0
    assert desk.frame().event.fill.price == 93
    assert desk.update().monitor.status == "CURRENT"
