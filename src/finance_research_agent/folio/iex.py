"""Explicit, local configuration for the market-data-only paper profile."""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from finance_research_agent.adapters.alpaca_quotes import IexQuotes
from finance_research_agent.adapters.exchange_calendar import ExchangeCalendarAdapter
from finance_research_agent.settings import Settings

from .models import Profile
from .monitor import MonitoredWorkbench
from .probe import trading_session


class PaperConfig(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    licensed_content_persistence: Literal["ALLOWED"]
    book: Profile


def load_profile(path: Path) -> Profile:
    info = path.lstat()
    if (
        path.is_symlink()
        or not path.is_file()
        or info.st_size > 32768
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
        or info.st_nlink != 1
    ):
        raise ValueError("expected a private regular file")
    config = PaperConfig.model_validate_json(path.read_bytes())
    book = config.book
    first, last = book.sessions[0].opens_at.date(), book.sessions[-1].opens_at.date()
    if book.source != "ALPACA_IEX" or (last - first).days > 120:
        raise ValueError("expected a bounded IEX profile")
    calendar = ExchangeCalendarAdapter()
    days = (first + timedelta(days=i) for i in range((last - first).days + 1))
    expected = tuple(trading_session(calendar, day) for day in days if calendar.is_trading_day(day))
    if expected != book.sessions:
        raise ValueError("trading sessions must match XNYS, including early closes")
    return book


def open_iex(root: Path, config: Path) -> MonitoredWorkbench:
    book = load_profile(config)
    source = IexQuotes(Settings(), book.instrument_id)
    return MonitoredWorkbench.open_feed(root, book, source, clock=lambda: datetime.now(UTC))
