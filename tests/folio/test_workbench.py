"""Observable workbench behavior through the real synthetic SQLite journal."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import uuid4

import pytest

from finance_research_agent.folio import journal, tape, views, workbench
from finance_research_agent.folio.journal import IntegrityFailure, Journal
from finance_research_agent.folio.models import Balance
from finance_research_agent.folio.workbench import Advance, Ticket, Unavailable, Workbench

from .synthetic import profile


def test_review_then_confirm_exactly_once_and_reopen(tmp_path):
    desk = Workbench.open(tmp_path)
    before = desk.frame()
    assert before.account.shares == 6
    assert before.account.equity == Decimal("2018.00")
    assert before.account.settled == 999 and before.account.unsettled == 407
    ticket = Ticket(expected_version=before.account.version, side="BUY", quantity=4, stop="95")
    preview = desk.preview(ticket)
    assert preview.event.fill.price == Decimal("102.01")
    assert preview.total == Decimal("409.04")
    assert desk.frame() == before
    receipt = desk.confirm(preview.command_id)
    assert desk.confirm(preview.command_id) == receipt
    after = Workbench.open(tmp_path)
    assert after.confirm(preview.command_id) == receipt
    assert after.receipt(preview.command_id) == receipt
    assert after.frame().account.shares == 10
    assert after.frame().account.settled == Decimal("589.96")
    assert after.frame().protection_event == before.protection_event == 50
    assert after.frame(at=before.cursor).account == before.account


def test_restart_drops_unconfirmed_reviews_without_creating_a_receipt(tmp_path):
    desk = Workbench.open(tmp_path)
    before = desk.frame()
    ticket = Ticket(expected_version=before.account.version, side="SELL", quantity=1)
    review = desk.preview(ticket)
    restarted = Workbench.open(tmp_path)
    with pytest.raises(Unavailable, match="REVIEW_EXPIRED"):
        restarted.confirm(review.command_id)
    with pytest.raises(Unavailable, match="RECEIPT_NOT_FOUND"):
        restarted.receipt(review.command_id)
    assert restarted.frame() == before


@pytest.fixture()
def desk(tmp_path):
    return Workbench.open(tmp_path)


def step(desk):
    instruction = Advance(command_id=f"step-{uuid4().hex}", expected_version=desk.update().version)
    return desk.advance(instruction)


def test_one_cent_loss_preserves_money_and_normalizes_display_percentage(desk):
    quote = desk.frame().account.last_quote
    state = Balance(
        version=3,
        effective_at=quote.observed_at,
        settled=Decimal("877.99"),
        shares=11,
        cost=Decimal("1122.01"),
        stop=Decimal("95"),
        last_quote=quote,
    )
    display = views.account(state).model_dump(mode="json")
    assert display["unrealized"] == "-0.01"
    assert display["return_percent"] == "0.00"
    assert display["equity"] == "1999.99"


def test_chart_and_account_are_cut_at_the_selected_receipt(desk):
    data = desk.book.path.read_bytes()
    current = desk.frame()
    opening = desk.frame(1)
    assert opening.quote_status == "UNAVAILABLE" and opening.change is None
    assert opening.account.equity == 2000 and opening.previous is None
    assert opening.protection_event is None
    assert opening.next_step is None and len(opening.timeline) == 1
    fills = [i for i, point in enumerate(current.timeline, start=1) if point.quantity]
    first = desk.frame(fills[0])
    assert first.historical and first.next_step is None
    assert first.timeline == current.timeline[: fills[0]]
    assert first.timeline[-1].price == 100 and first.timeline[-1].bid == Decimal("99.99")
    assert first.previous.shares == 0 and first.account.shares == 10
    assert first.account.equity == Decimal("1998.90")
    assert first.account.average_cost == Decimal("100.10")
    assert first.account.return_percent == Decimal("-0.11")
    assert first.account.last_quote.observed_at == first.timeline[-1].at
    assert first.event.request.action.stop == 95
    assert not any(p.kind == "SELL" for p in first.timeline)
    assert desk.book.path.read_bytes() == data
    step(desk)
    assert desk.frame(fills[0]) == first
    with pytest.raises(Unavailable, match="FRAME_NOT_FOUND"):
        desk.frame(desk.update().cursor + 1)


def test_settlement_blocks_orders_on_carried_bid_then_gap_protects_remaining(desk):
    for _ in range(5):
        assert step(desk).kind == "MARK"
    assert desk.frame().next_step == "SETTLE"
    paid = step(desk)
    assert paid.kind == "SETTLE" and paid.released[0].amount == 407
    assert desk.frame().quote_status == "CARRIED"
    with pytest.raises(Unavailable, match="QUOTE_UNAVAILABLE"):
        desk.preview(Ticket(expected_version=paid.state.version, side="SELL", quantity=1))
    stopped = step(desk)
    assert stopped.kind == "STOP" and stopped.fill.quantity == 6 and stopped.fill.price == 94
    assert stopped.state.stop is None and stopped.state.unsettled == 563
    assert desk.frame().protection_event == 50
    assert step(desk).kind == step(desk).kind == "MARK"
    assert desk.frame().protection_event is None
    assert step(desk).state.settled == 1969
    assert step(desk).state.equity == 1969
    assert desk.frame().next_step is None
    with pytest.raises(Unavailable, match="END_OF_TAPE"):
        step(desk)


def test_sale_full_exit_and_new_protection(desk):
    version = desk.update().version
    for quantity in (4, 2):
        review = desk.preview(Ticket(expected_version=version, side="SELL", quantity=quantity))
        sold = desk.confirm(review.command_id)
        assert sold.state.stop == (95 if quantity == 4 else None)
        assert sold.state.settled == 999
        version = sold.state.version
    assert sold.state.shares == 0 and sold.state.realized == 16
    assert sold.state.unsettled == 1017
    with pytest.raises(Unavailable, match="RISK_LIMIT"):
        desk.preview(Ticket(expected_version=version, side="BUY", quantity=4, stop="5"))
    with pytest.raises(Unavailable, match="ENTRY_STOP_INVALID"):
        desk.preview(Ticket(expected_version=version, side="BUY", quantity=1, stop="102"))
    review = desk.preview(Ticket(expected_version=version, side="BUY", quantity=4, stop="98.25"))
    assert desk.confirm(review.command_id).state.stop == Decimal("98.25")
    assert desk.frame().protection_event == desk.frame().cursor


def test_previews_conditions_and_competing_confirmations(desk, monkeypatch):
    version = desk.update().version
    buy = Ticket(expected_version=version, side="BUY", quantity=1, stop="95")
    with pytest.raises(Unavailable, match="CASH_LIMIT"):
        desk.preview(buy.model_copy(update={"quantity": 10}))
    with pytest.raises(Unavailable, match="STOP_CONFLICT"):
        desk.preview(buy.model_copy(update={"stop": "94"}))
    with pytest.raises(Unavailable, match="INSUFFICIENT_SHARES"):
        desk.preview(Ticket(expected_version=version, side="SELL", quantity=7))
    first = desk.preview(buy)
    competing = desk.preview(buy)
    with ThreadPoolExecutor(max_workers=2) as pool:
        receipts = list(pool.map(desk.confirm, [first.command_id, first.command_id]))
    assert receipts[0] == receipts[1]
    assert desk.update().version == version + 1
    with pytest.raises(Unavailable, match="STALE_VERSION"):
        desk.confirm(competing.command_id)
    with pytest.raises(Unavailable, match="STALE_VERSION"):
        desk.preview(buy)
    remaining = desk.preview(buy.model_copy(update={"expected_version": version + 1}))
    monkeypatch.setattr(workbench, "monotonic", lambda: float("inf"))
    with pytest.raises(Unavailable, match="REVIEW_EXPIRED"):
        desk.confirm(remaining.command_id)
    assert desk.update().version == version + 1


def test_step_retry_conflict_and_read_only_full_journal(desk, monkeypatch):
    request = Advance(command_id=f"step-{uuid4().hex}", expected_version=desk.update().version)
    recorded = desk.advance(request)
    monkeypatch.setattr(journal, "MAX_RECORDS", desk.update().cursor)
    assert desk.advance(request) == recorded
    with pytest.raises(Unavailable, match="IDEMPOTENCY_CONFLICT"):
        desk.advance(request.model_copy(update={"expected_version": recorded.state.version}))
    assert desk.frame().at_capacity and desk.frame().next_step is None
    with pytest.raises(Unavailable, match="JOURNAL_FULL"):
        step(desk)


def test_do_not_replace_another_profile_or_commit_partial_seed(tmp_path):
    existing = Journal.create(tmp_path, profile())
    data = existing.path.read_bytes()
    with pytest.raises(IntegrityFailure):
        Workbench.open(tmp_path)
    assert existing.path.read_bytes() == data
    invalid = tmp_path / "invalid"
    invalid.mkdir(mode=0o700)
    with pytest.raises(ValueError, match="invalid synthetic seed"):
        Journal.create(invalid, tape.PROFILE, seed=tape.seed()[1:3])
    with pytest.raises(IntegrityFailure):
        Journal(invalid).replay()
