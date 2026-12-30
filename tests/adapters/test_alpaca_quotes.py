"""Only the allowlisted IEX stock quote endpoints may supply this simulation."""

import json
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest
from pydantic import SecretStr

from finance_research_agent.adapters.alpaca_quotes import IexQuotes
from finance_research_agent.adapters.http_client import SafeHttpClient
from finance_research_agent.folio.quotes import FeedError
from finance_research_agent.settings import Settings

TICK = {
    "t": "2026-12-29T15:34:00.873123456Z",
    "bp": 99.99,
    "ap": 100,
    "bs": 30,
    "as": 20,
    "bx": "V",
    "ax": "V",
    "c": ["R"],
    "z": "B",
}
NOW = datetime(2026, 12, 29, 15, 34, 1, tzinfo=UTC)


def client(handler, settings=None):
    def factory(policy, **kwargs):
        assert policy.allowed_https_domains == ("data.alpaca.markets",)
        assert not policy.allow_redirects
        return SafeHttpClient(
            policy,
            transport=httpx.MockTransport(handler),
            resolver=lambda *args: ("8.8.8.8",),
            **kwargs,
        )

    return IexQuotes(
        settings
        or Settings(
            alpaca_api_key=SecretStr("fictional-id"), alpaca_api_secret=SecretStr("fictional-value")
        ),
        "SPY",
        clock=lambda: NOW,
        factory=factory,
    )


def test_latest_and_history_preserve_exact_timestamp_sizes_symbol_and_paging():
    seen = []

    def handler(req):
        assert req.method == "GET" and req.url.host == "data.alpaca.markets"
        assert req.url.scheme == "https"
        assert req.headers["APCA-API-KEY-ID"] == "fictional-id"
        assert req.headers["APCA-API-SECRET-KEY"] == "fictional-value"
        query = dict(req.url.params)
        assert query["symbols"] == "SPY" and query["feed"] == "iex" and query["currency"] == "USD"
        seen.append(req.url.path)
        if req.url.path == "/v2/stocks/quotes/latest":
            return httpx.Response(200, json={"quotes": {"SPY": TICK}})
        assert req.url.path == "/v2/stocks/quotes"
        assert query["start"] == query["end"] == TICK["t"]
        assert query["asof"] == "-" and query["sort"] == "asc"
        assert query.get("page_token") == "abc"
        return httpx.Response(200, json={"quotes": {"SPY": [TICK]}, "next_page_token": None})

    source = client(handler)
    quote = source.latest()
    assert quote.stamp == TICK["t"] and quote.bid == Decimal("99.99")
    assert quote.sizes.bid == 30 and quote.sizes.ask == 20 and quote.sizes.unit == "SHARES"
    page = source.history(quote.stamp, quote.stamp, "abc")
    assert page.quotes == (quote,) and page.next_token is None
    assert len(seen) == 2


@pytest.mark.parametrize(
    "code,reason",
    [
        (401, "AUTH_FAILED"),
        (403, "PERMISSION_DENIED"),
        (429, "RATE_LIMITED"),
        (503, "DISCONNECTED"),
    ],
)
def test_errors_are_distinct_and_redacted(code, reason):
    source = client(lambda req: httpx.Response(code, json={"detail": "fictional-value"}))
    with pytest.raises(FeedError, match=reason) as caught:
        source.latest()
    assert "fictional" not in repr(caught.value)
    assert "fictional" not in repr(source)


@pytest.mark.parametrize(
    "change",
    [
        {"bx": "Q"},
        {"ax": "N"},
        {"bp": 0},
        {"ap": -1},
        {"bp": 101},
        {"bs": 0},
        {"as": True},
        {"bs": 1.2},
        {"bs": "3"},
        {"t": "2025-11-01T15:00:00Z"},
        {"t": "2026-12-29T15:00:00"},
        {"t": "2026-12-29T15:00:00.1234567891Z"},
        {"c": ["H"]},
        {"bp": 1.000000001},
    ],
)
def test_unusable_or_ambiguous_quotes_rejected(change):
    source = client(lambda req: httpx.Response(200, json={"quotes": {"SPY": TICK | change}}))
    with pytest.raises(FeedError):
        source.latest()


def test_no_credentials_no_request_and_no_redirect_or_mixed_feed(tmp_path):
    missing = client(lambda req: pytest.fail("unexpected request"), Settings(data_dir=tmp_path))
    with pytest.raises(FeedError, match="CREDENTIALS_MISSING"):
        missing.latest()
    for payload in (
        {"quotes": {"QQQ": TICK}},
        {"quotes": {"SPY": TICK, "QQQ": TICK}},
        {"quotes": {"SPY": TICK}, "feed": "sip"},
        {"quotes": {"SPY": TICK}, "currency": "EUR"},
    ):
        source = client(lambda req: httpx.Response(200, json=payload))
        with pytest.raises(FeedError):
            source.latest()
    headers = {"location": "https://unrelated.test/data"}
    with pytest.raises(FeedError):
        client(lambda req: httpx.Response(302, headers=headers)).latest()


def test_duplicate_json_keys_and_incomplete_pages_rejected():
    data = json.dumps({"quotes": {"SPY": TICK}}).replace('"bs": 30', '"bs": 30, "bs": 40')
    source = client(
        lambda req: httpx.Response(200, content=data, headers={"content-type": "application/json"})
    )
    with pytest.raises(FeedError):
        source.latest()
    for extra in ({}, {"next_page_token": ""}, {"next_page_token": 123}):
        history = client(lambda req: httpx.Response(200, json={"quotes": {"SPY": [TICK]}} | extra))
        with pytest.raises(FeedError):
            history.history(TICK["t"], TICK["t"])


@pytest.mark.parametrize(
    "error_type", [httpx.RemoteProtocolError, httpx.LocalProtocolError, httpx.DecodingError]
)
def test_network_protocol_error_redacts_provider_details_and_allows_reconnect(error_type):
    calls = []

    def handler(req):
        calls.append(req.url.path)
        if len(calls) == 1:
            raise error_type("fictional-value")
        return httpx.Response(200, json={"quotes": {"SPY": TICK}})

    source = client(handler)
    with pytest.raises(FeedError, match="DISCONNECTED") as caught:
        source.latest()
    assert "fictional" not in repr(caught.value)
    assert source.latest().stamp == TICK["t"]


def test_local_budget_counts_both_paths_without_contacting_the_server_over_limit(monkeypatch):
    from finance_research_agent.adapters import alpaca_quotes

    calls = []
    clock = [100.0]
    monkeypatch.setattr(alpaca_quotes, "monotonic", lambda: clock[0])
    monkeypatch.setattr(alpaca_quotes, "_CALLS_PER_MINUTE", 2)

    def handler(req):
        calls.append(req.url.path)
        if req.url.path.endswith("/latest"):
            return httpx.Response(200, json={"quotes": {"SPY": TICK}})
        assert req.url.params["sort"] == "desc" and req.url.params["limit"] == "1"
        return httpx.Response(200, json={"quotes": {"SPY": [TICK]}, "next_page_token": "more"})

    source = client(handler)
    anchor = source.latest()
    assert source.history(anchor.stamp, anchor.stamp, descending=True, limit=1).quotes == (anchor,)
    with pytest.raises(FeedError, match="RATE_LIMITED"):
        source.latest()
    assert len(calls) == 2
    clock[0] += 60
    assert source.latest() == anchor
    assert len(calls) == 3


def test_read_only_http_pages_through_restart_to_a_single_recovered_local_fill(tmp_path):
    from datetime import timedelta

    from finance_research_agent.folio.monitor import MonitoredWorkbench
    from tests.folio.market import buy, policy

    ticks = [TICK]
    online = True
    seen = []

    def handler(req):
        query = req.url.params
        assert req.method == "GET" and req.url.host == "data.alpaca.markets"
        assert query["feed"] == "iex" and query["symbols"] == "SPY"
        if not online:
            return httpx.Response(503, json={"message": "unavailable"})
        if req.url.path == "/v2/stocks/quotes/latest":
            return httpx.Response(200, json={"quotes": {"SPY": ticks[-1]}})
        assert req.url.path == "/v2/stocks/quotes"
        rows = [item for item in ticks if query["start"] <= item["t"] <= query["end"]]
        if query["sort"] == "desc":
            rows.reverse()
        offset = int(query.get("page_token", "0"))
        seen.append((query["sort"], offset))
        following = str(offset + 1) if len(rows) > offset + 1 else None
        return httpx.Response(
            200, json={"quotes": {"SPY": [rows[offset]]}, "next_page_token": following}
        )

    now = NOW
    desk = MonitoredWorkbench.open_feed(tmp_path, policy(), client(handler), clock=lambda: now)
    desk.poll()
    order = buy(desk)
    entry = desk.confirm(order.command_id)
    assert entry.fill.reference == 100 and entry.fill.quantity == 6
    online = False
    desk.poll()
    assert desk.update().monitor.reason == "DISCONNECTED"
    ticks.append(
        TICK | {"bp": 94, "ap": 94.01, "bs": 6, "as": 1, "t": "2026-12-29T15:34:01.123456001Z"}
    )
    ticks.append(TICK | {"bp": 105, "ap": 105.01, "t": "2026-12-29T15:34:01.123456002Z"})
    online = True
    now += timedelta(seconds=15)
    ticks.append(TICK | {"bp": 104, "ap": 104.01, "t": "2026-12-29T15:34:15.009876543Z"})
    seen.clear()
    recovered = MonitoredWorkbench.open_feed(tmp_path, policy(), client(handler), clock=lambda: now)
    recovered.poll()
    assert seen == [(side, i) for side in ("asc", "desc") for i in range(4)]
    frame = recovered.frame()
    assert frame.monitor.status == "CURRENT" and frame.account.last_quote.bid == 104
    assert frame.event.fill.reference == 94 and frame.account.shares == 0
    assert frame.event.request.action.quote.stamp == ticks[1]["t"]
    assert recovered.confirm(order.command_id) == entry
    assert [r.kind for r in recovered.book.replay()] == ["FUND", "BUY", "STOP"]
    assert b"fictional-value" not in recovered.book.path.read_bytes()
    assert "fictional-value" not in frame.model_dump_json()
