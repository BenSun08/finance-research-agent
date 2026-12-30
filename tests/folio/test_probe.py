"""Offline tests for opt-in IEX diagnostics, rights checks and session configuration."""

import json
import sys
from datetime import UTC, date, datetime, timedelta

import pytest
from pydantic import SecretStr, ValidationError

from finance_research_agent.adapters.exchange_calendar import ExchangeCalendarAdapter
from finance_research_agent.folio import iex, probe
from finance_research_agent.folio.models import Session
from finance_research_agent.folio.quotes import FeedError, Page
from finance_research_agent.settings import Settings

from .market import OPEN, Market, policy


@pytest.fixture(scope="module")
def calendar():
    return ExchangeCalendarAdapter()


def quote_samples():
    market = Market()
    market.now = OPEN - timedelta(days=1) + timedelta(hours=6, minutes=29, seconds=58)
    old = market.push("109")
    left = market.quotes.pop(0)
    market.now = left.observed_at
    market.quotes.append(left)
    right = market.push("101")
    ticks = iter([left, right])
    market.latest = lambda: next(ticks)
    return market, old, left, right


def test_probe_proves_distinct_recent_anchors_and_prior_sample_without_prices(calendar):
    market, old, left, right = quote_samples()
    result = probe.probe("SPY", market, calendar, lambda: market.now)
    assert result["latest"] == "FRESH" and result["observed"] == left.stamp
    assert result["recent_history"]["count"] == 2
    assert result["recent_history"]["start"] == left.stamp
    assert result["recent_history"]["end"] == right.stamp
    assert len(result["recent_history"]["sha256"]) == 64
    assert result["previous_session"]["start"] == old.stamp
    assert result["previous_session"]["count"] == 1
    assert "99.99" not in json.dumps(result) and "bid" not in json.dumps(result)


@pytest.mark.parametrize(
    "failure,expected",
    [
        ("denied", "PERMISSION_DENIED"),
        ("missing", "HISTORY_INCOMPLETE"),
        ("unchanged", "HISTORY_INCOMPLETE"),
        ("stale", "STALE_QUOTE"),
    ],
)
def test_current_rights_and_backfill_rights_are_independent(calendar, failure, expected):
    market, _, left, right = quote_samples()
    original = market.history

    def history(start, end, *args, **kw):
        if start >= left.stamp:
            if failure == "denied":
                raise FeedError("PERMISSION_DENIED")
            if failure == "missing":
                return Page((left,))
        return original(start, end, *args, **kw)

    def latest():
        if not getattr(latest, "seen", False):
            latest.seen = True
            return left
        if failure == "stale":
            market.now += timedelta(seconds=10)
        return left if failure == "unchanged" else right

    market.history = history
    market.latest = latest
    result = probe.probe("SPY", market, calendar, lambda: market.now)
    assert result["latest"] == "FRESH" and result["recent_history"] == expected
    assert result["previous_session"]["status"] == "MATCHED"


def test_closed_market_probes_only_previous_session(calendar):
    market, _, _, _ = quote_samples()
    market.latest = lambda: pytest.fail("latest should not be requested")
    result = probe.probe("SPY", market, calendar, lambda: OPEN + timedelta(hours=7))
    assert result["latest"] == "OUTSIDE_SESSION"
    assert result["recent_history"] == "NOT_TESTED"
    assert result["previous_session"]["status"] == "MATCHED"


@pytest.mark.parametrize("reason", ["CREDENTIALS_MISSING", "AUTH_FAILED", "RATE_LIMITED"])
def test_auth_and_budget_failures_stop_redundant_requests(calendar, reason):
    def fail():
        raise FeedError(reason)

    market = Market()
    market.latest = fail
    market.history = lambda *a, **kw: pytest.fail("redundant request")
    assert probe.probe("SPY", market, calendar, lambda: market.now) == {
        "latest": reason,
        "previous_session": "NOT_TESTED",
        "recent_history": "NOT_TESTED",
    }


def test_no_prior_history_can_pass_as_verified_retention(calendar):
    market, _, left, _ = quote_samples()
    original = market.history
    market.history = lambda start, *a, **kw: (
        Page(()) if start < left.stamp else original(start, *a, **kw)
    )
    result = probe.probe("SPY", market, calendar, lambda: market.now)
    assert result["previous_session"] == "HISTORY_INCOMPLETE"
    assert result["recent_history"]["status"] == "MATCHED"


def test_live_flag_required_missing_credentials_emit_only_safe_metadata(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["probe"])
    monkeypatch.setattr(probe, "Settings", lambda: pytest.fail("unrequested settings read"))
    with pytest.raises(SystemExit, match="2"):
        probe.main()
    monkeypatch.setattr(sys, "argv", ["probe", "--live"])
    monkeypatch.setattr(probe, "Settings", lambda: Settings(data_dir=tmp_path))
    with pytest.raises(SystemExit, match="2"):
        probe.main()
    result = json.loads(capsys.readouterr().out)
    assert result["latest"] == "CREDENTIALS_MISSING"
    assert result["retention_permission"] == "UNVERIFIED"
    assert result["simulation_only"] and result["coverage"] == "SINGLE_EXCHANGE"
    assert not list(tmp_path.iterdir())


def test_probe_command_passes_only_with_all_samples(monkeypatch, capsys):
    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return OPEN + timedelta(seconds=3)

    monkeypatch.setattr(probe, "datetime", Fixed)
    monkeypatch.setattr(sys, "argv", ["probe", "--live", "--symbol", "SPY"])
    monkeypatch.setattr(
        probe,
        "Settings",
        lambda: Settings(
            alpaca_api_key=SecretStr("fictional-key"),
            alpaca_api_secret=SecretStr("fictional-value"),
        ),
    )
    market, *_ = quote_samples()
    monkeypatch.setattr(probe, "IexQuotes", lambda *args: market)
    probe.main()
    output = capsys.readouterr().out
    assert json.loads(output)["recent_history"]["status"] == "MATCHED"
    assert "fictional" not in output


def write_config(path, book=None, **updates):
    content = {
        "licensed_content_persistence": "ALLOWED",
        "book": (book or policy()).model_dump(mode="json"),
    }
    path.write_text(json.dumps(content | updates))
    path.chmod(0o600)
    return path


def test_iex_profile_requires_owner_file_explicit_rights_and_frozen_calendar(tmp_path, monkeypatch):
    file = tmp_path / "paper.json"
    assert iex.load_profile(write_config(file)) == policy()
    file.chmod(0o644)
    with pytest.raises(ValueError, match="private"):
        iex.load_profile(file)
    file.chmod(0o600)
    link = tmp_path / "link"
    link.symlink_to(file)
    with pytest.raises(ValueError, match="private"):
        iex.load_profile(link)
    for flag in (None, "NONE", "METADATA_ONLY", True):
        with pytest.raises(ValidationError):
            iex.load_profile(write_config(file, licensed_content_persistence=flag))
    with pytest.raises(ValidationError):
        iex.load_profile(write_config(file, broker="unavailable"))
    file.write_text(json.dumps({"book": policy().model_dump(mode="json")}))
    with pytest.raises(ValidationError):
        iex.load_profile(file)

    monkeypatch.setattr(iex, "Settings", lambda: Settings(data_dir=tmp_path))
    desk = iex.open_iex(tmp_path / "state", write_config(file))
    assert desk.frame().account.shares == 0 and desk.frame().cursor == 1
    assert desk.frame().monitor.status == "RECOVERING"
    assert not desk.frame().next_step


def test_early_close_holiday_and_missing_sessions_are_rejected(tmp_path, calendar):
    day = date(2026, 11, 27)
    early = probe.trading_session(calendar, day)
    assert early.closes_at == datetime(2026, 11, 27, 18, tzinfo=UTC)
    dates = (day, date(2026, 11, 30), date(2026, 12, 1), date(2026, 12, 2))
    valid = policy(funded_at=early.opens_at, sessions=(early,), settlement_dates=dates)
    file = tmp_path / "paper.json"
    assert iex.load_profile(write_config(file, valid)) == valid
    normal = Session(opens_at=early.opens_at, closes_at=early.closes_at + timedelta(hours=3))
    holiday = Session(
        opens_at=early.opens_at - timedelta(days=1),
        closes_at=early.closes_at - timedelta(days=1),
    )
    gap = probe.trading_session(calendar, dates[2])
    for sessions in ((normal,), (holiday, early), (early, gap)):
        invalid = policy(
            funded_at=holiday.opens_at,
            sessions=sessions,
            settlement_dates=(holiday.opens_at.date(), *dates),
        )
        with pytest.raises(ValueError, match="XNYS"):
            iex.load_profile(write_config(file, invalid))


@pytest.mark.parametrize(
    "changes",
    [
        {"max_quote_age_seconds": 6},
        {"instrument_id": "spy"},
        {"instrument_id": "SPY,QQQ"},
        {"funded_at": OPEN + timedelta(seconds=1)},
        {"settlement_dates": (OPEN.date(),)},
    ],
)
def test_reject_looser_ages_bad_symbols_or_incomplete_dates(changes):
    with pytest.raises(ValueError):
        policy(**changes)


def test_bad_symbol_is_not_echoed_to_diagnostic_output(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["probe", "--live", "--symbol", "invalid-symbol"])
    monkeypatch.setattr(probe, "Settings", lambda: Settings(data_dir=tmp_path))
    with pytest.raises(SystemExit, match="2"):
        probe.main()
    output = capsys.readouterr().out
    assert "invalid-symbol" not in output
    assert json.loads(output)["latest"] == "CONFIGURATION_UNAVAILABLE"
