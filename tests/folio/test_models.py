"""Frozen inputs must remain strict across Python and JSON readers."""

import json
from datetime import timedelta
from decimal import Decimal as D

import pytest
from pydantic import ValidationError

from finance_research_agent.domain.types import canonical_bytes
from finance_research_agent.folio.models import Buy, Command, Profile, Quote, Session

from .synthetic import FRIDAY, lifecycle, profile, quote


@pytest.mark.parametrize(
    "amount",
    [
        0,
        0.0,
        "10",
        D(0),
        D(-1),
        D("-0"),
        D("NaN"),
        D("Infinity"),
        D("0.001"),
        D("1000000000000000.01"),
    ],
)
def test_capital_is_positive_bounded_decimal_money(amount):
    with pytest.raises(ValidationError):
        profile(capital=amount)


@pytest.mark.parametrize("shares", [0, -1, True, 1.5, "2", 1_000_000_001])
def test_only_bounded_positive_whole_shares(shares):
    with pytest.raises(ValidationError):
        Buy(quote=quote(), quantity=shares, stop=D(95))


@pytest.mark.parametrize(
    "changes",
    [
        {"bid": "0"},
        {"ask": "1"},
        {"bid": "1.000000001"},
        {"ask": "1000000000001"},
        {"at": FRIDAY.replace(tzinfo=None)},
        {"source": "external"},
        {"basis": "ADJUSTED"},
    ],
)
def test_invalid_quote(changes):
    with pytest.raises(ValidationError):
        quote(**changes)


def test_required_terms_and_wire_values_are_strict():
    p = profile()
    assert Profile.model_validate_json(canonical_bytes(p)) == p
    raw = json.loads(canonical_bytes(p))
    assert raw["capital"] == "2000.00"
    for key in ("fee", "slippage_bps", "max_stop_risk", "max_exposure", "settlement_dates"):
        with pytest.raises(ValidationError):
            Profile.model_validate_json(json.dumps({k: v for k, v in raw.items() if k != key}))
    for changes in (
        {"fee": 0},
        {"capital": 100.1},
        {"fee": "-0.00"},
        {"fee": "1e10000"},
        {"currency": "EUR"},
        {"profile": "future"},
        {"actor": "unsupported"},
    ):
        with pytest.raises(ValidationError):
            Profile.model_validate_json(json.dumps(raw | changes))
    wire = quote().model_dump(mode="json")
    with pytest.raises(ValidationError):
        Quote.model_validate_json(json.dumps(wire | {"ask": 100.0}))
    for request in lifecycle():
        assert Command.model_validate_json(canonical_bytes(request)) == request
    with pytest.raises(ValidationError):
        p.fee = D(10)


def test_calendar_is_fixed_ordered_and_unambiguous():
    p = profile()
    with pytest.raises(ValidationError):
        profile(sessions=p.sessions[::-1])
    with pytest.raises(ValidationError):
        profile(settlement_dates=(FRIDAY.date(), FRIDAY.date()))
    with pytest.raises(ValidationError):
        profile(settlement_dates=((FRIDAY + timedelta(days=1)).date(),))
    with pytest.raises(ValidationError):
        Session(opens_at=FRIDAY, closes_at=FRIDAY)
