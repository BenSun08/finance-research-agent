"""Local paper session. Only the journal commits financial effects."""

from collections import OrderedDict
from datetime import datetime
from decimal import Decimal, localcontext
from pathlib import Path
from threading import RLock
from time import monotonic
from typing import Annotated, Literal, Self
from uuid import uuid4

from pydantic import Field, model_validator

from . import journal, tape
from .ledger import apply
from .models import (
    ARITHMETIC,
    Balance,
    Buy,
    Command,
    Money,
    Profile,
    Quantity,
    Quote,
    Receipt,
    Sell,
)
from .views import Account, Frame, Update, View, account, project

Version = Annotated[int, Field(ge=1, le=journal.MAX_RECORDS)]
OrderId = Annotated[str, Field(pattern=r"^order-[a-f0-9]{32}$")]
StepId = Annotated[str, Field(pattern=r"^step-[a-f0-9]{32}$")]
PREVIEW_SECONDS = 120


class Ticket(View):
    expected_version: Version
    side: Literal["BUY", "SELL"]
    quantity: Quantity
    stop: Annotated[str, Field(pattern=r"^[0-9]{1,12}(\.[0-9]{1,8})?$")] | None = None

    @model_validator(mode="after")
    def protection(self) -> Self:
        if self.side == "BUY" and (self.stop is None or Decimal(self.stop) <= 0):
            raise ValueError("a buy requires a positive stop")
        if self.side == "SELL" and self.stop is not None:
            raise ValueError("a sale cannot replace protection")
        return self


class Confirmation(View):
    command_id: OrderId
    decision: Literal["CONFIRM"]


class Advance(View):
    command_id: StepId
    expected_version: Version


class Preview(View):
    command_id: str
    event: Receipt
    total: Money
    before: Account
    projected: Account


class Unavailable(ValueError):
    """Closed reason code safe for display at the local transport boundary."""


class Workbench:
    def __init__(self, book: journal.Journal, profile: Profile = tape.PROFILE):
        self.book = book
        self.profile = profile
        self._reviews: OrderedDict[str, tuple[float, Command]] = OrderedDict()
        self._lock = RLock()

    @classmethod
    def open(cls, root: Path) -> Self:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        book = journal.Journal(root)
        if not book.path.exists():
            book = journal.Journal.create(root, tape.PROFILE, seed=tape.seed())
        desk = cls(book)
        desk._history()
        return desk

    def _history(self) -> tuple[Receipt, ...]:
        rows = self.book.replay()
        if rows[0].request != self.profile:
            raise journal.IntegrityFailure("unexpected workbench profile")
        return rows

    def frame(self, at: int | None = None) -> Frame:
        rows = self._history()
        if at is not None and not 1 <= at <= len(rows):
            raise Unavailable("FRAME_NOT_FOUND")
        return project(rows[:at], historical=at is not None)

    def update(self) -> Update:
        rows = self._history()
        current = rows[-1].state
        return Update(cursor=len(rows), version=current.version, quote=current.last_quote)

    def receipt(self, command_id: str) -> Receipt:
        for row in self._history():
            if row.command_id == command_id:
                return row
        raise Unavailable("RECEIPT_NOT_FOUND")

    @staticmethod
    def _check(rows: tuple[Receipt, ...], version: int) -> None:
        if rows[-1].state.version != version:
            raise Unavailable("STALE_VERSION")
        if len(rows) >= journal.MAX_RECORDS:
            raise Unavailable("JOURNAL_FULL")

    def preview(self, ticket: Ticket) -> Preview:
        rows = self._history()
        self._check(rows, ticket.expected_version)
        state = rows[-1].state
        last = state.last_quote
        if last is None or last.observed_at != state.effective_at:
            raise Unavailable("QUOTE_UNAVAILABLE")
        # A manual ticket samples the displayed spread again at the same
        # synthetic instant. It never consumes an unseen future price.
        quote = last.model_copy(update={"sequence": last.sequence + 1})
        return self._review(ticket, state, quote, quote.observed_at)

    def _review(
        self, ticket: Ticket, state: Balance, quote: Quote, recorded_at: datetime
    ) -> Preview:
        action: Buy | Sell
        if ticket.side == "BUY" and ticket.stop is not None:
            action = Buy(quote=quote, quantity=ticket.quantity, stop=Decimal(ticket.stop))
        else:
            action = Sell(quote=quote, quantity=ticket.quantity)
        request = Command(
            portfolio_id=self.profile.portfolio_id,
            command_id=f"order-{uuid4().hex}",
            expected_version=ticket.expected_version,
            effective_at=quote.observed_at,
            action=action,
        )
        result = apply(self.profile, state, request, recorded_at=recorded_at)
        if result.reason or not result.fill:
            raise Unavailable(result.reason or "QUOTE_UNAVAILABLE")
        with localcontext(ARITHMETIC):
            fee = result.fill.fee
            total = result.fill.gross + (fee if ticket.side == "BUY" else -fee)
        with self._lock:
            self._reviews[request.command_id] = (monotonic() + PREVIEW_SECONDS, request)
            if len(self._reviews) > 128:
                self._reviews.popitem(last=False)
        return Preview(
            command_id=request.command_id,
            event=result,
            total=total,
            before=account(state),
            projected=account(result.state),
        )

    def confirm(self, command_id: str) -> Receipt:
        with self._lock:
            rows = self._history()
            for row in rows:
                if row.command_id == command_id and command_id.startswith("order-"):
                    return row
            review = self._reviews.get(command_id)
            if review is None or monotonic() >= review[0]:
                raise Unavailable("REVIEW_EXPIRED")
            request = review[1]
            self._check(rows, request.expected_version)
            return self.book.submit(request, recorded_at=request.effective_at)

    def advance(self, step: Advance) -> Receipt:
        with self._lock:
            rows = self._history()
            for row in rows:
                if row.command_id == step.command_id and isinstance(row.request, Command):
                    if row.request.expected_version != step.expected_version:
                        raise Unavailable("IDEMPOTENCY_CONFLICT")
                    return row
            self._check(rows, step.expected_version)
            request = tape.next_step(rows[-1].state, step.command_id)
            if request is None:
                raise Unavailable("END_OF_TAPE")
            return self.book.submit(request, recorded_at=request.effective_at)
