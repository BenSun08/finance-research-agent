"""Read-only Alpaca IEX stock quotes. No alternate feed or trading client."""

import json
import re
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from time import monotonic
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from finance_research_agent.adapters.alpaca import MARKET_DATA_HOST
from finance_research_agent.adapters.http_client import (
    AllowedRequest,
    SafeHttpClient,
)
from finance_research_agent.domain.enums import SourceRole
from finance_research_agent.domain.policies import SourcePolicy
from finance_research_agent.domain.types import FrozenMap
from finance_research_agent.folio.models import Observation, Sizes
from finance_research_agent.folio.quotes import PAGE_SIZE, FeedError, Page
from finance_research_agent.settings import Settings

_CALLS_PER_MINUTE = 150
_TIME = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?Z")
_POLICY = SourcePolicy(
    version="1",
    quality_source_roles=(SourceRole.MARKET_DATA, SourceRole.MARKET_CALENDAR),
    allowed_adapters=("alpaca",),
    allowed_https_domains=(MARKET_DATA_HOST,),
    allowed_hosts_by_adapter=FrozenMap({"alpaca": (MARKET_DATA_HOST,)}),
    freshness_by_data_type=FrozenMap({"market_data": 5}),
    cache_retention_seconds=0,
    request_deadline_seconds=Decimal("3"),
    retry_attempts=0,
    retry_backoff_seconds=Decimal("1"),
    retry_jitter_seconds=Decimal("0.1"),
    per_run_request_budgets=FrozenMap({"market_data": _CALLS_PER_MINUTE}),
    maximum_response_bytes=1_000_000,
    allowed_content_types=("application/json",),
    excerpt_limits=FrozenMap({"application/json": 0}),
)


class _Tick(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    t: str
    bx: str
    ax: str
    bp: Decimal | int
    ap: Decimal | int
    bs: int
    ask_size: int = Field(alias="as")
    c: list[str]
    z: str

    def normalize(self, symbol: str) -> Observation:
        if self.bx != "V" or self.ax != "V":
            raise FeedError("WRONG_FEED")
        match = _TIME.fullmatch(self.t)
        if not match or self.c not in (["R"], ["R", "R"]) or self.z not in ("A", "B", "C"):
            raise FeedError("INVALID_QUOTE")
        digits = (match[2] or "").ljust(9, "0")
        at = datetime.fromisoformat(match[1]).replace(tzinfo=UTC, microsecond=int(digits[:6]))
        return Observation(
            source="ALPACA_IEX",
            instrument_id=symbol,
            observed_at=at,
            bid=Decimal(self.bp),
            ask=Decimal(self.ap),
            sizes=Sizes(bid=self.bs, ask=self.ask_size),
            submicro_ns=int(digits[6:]),
        )


_TICKS: TypeAdapter[list[_Tick]] = TypeAdapter(Annotated[list[_Tick], Field(max_length=PAGE_SIZE)])


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise FeedError("INVALID_QUOTE")
    return result


def _utc_now() -> datetime:
    return datetime.now(UTC)


class IexQuotes:
    """Only two GET paths, a fixed USD feed, one symbol and bounded responses."""

    def __init__(
        self,
        settings: Settings,
        symbol: str,
        *,
        clock: Callable[[], datetime] = _utc_now,
        factory: Callable[..., SafeHttpClient] = SafeHttpClient,
    ):
        if not re.fullmatch(r"[A-Z][A-Z0-9]{0,9}", symbol):
            raise ValueError("invalid instrument")
        self._settings = settings
        self._symbol = symbol
        self._clock = clock
        self._factory = factory
        self._calls: deque[float] = deque()

    def latest(self) -> Observation:
        return self._get(None).quotes[0]

    def history(
        self,
        start: str,
        end: str,
        token: str | None = None,
        *,
        descending: bool = False,
        limit: int = PAGE_SIZE,
    ) -> Page:
        if (
            not _TIME.fullmatch(start)
            or not _TIME.fullmatch(end)
            or start > end
            or not 1 <= limit <= PAGE_SIZE
        ):
            raise FeedError("HISTORY_INCOMPLETE")
        query = {
            "start": start,
            "end": end,
            "asof": "-",
            "sort": "desc" if descending else "asc",
            "limit": str(limit),
        }
        if token is not None:
            query["page_token"] = token
        return self._get(query)

    def _get(self, history: dict[str, str] | None) -> Page:
        key, secret = self._settings.alpaca_api_key, self._settings.alpaca_api_secret
        if not key or not secret:
            raise FeedError("CREDENTIALS_MISSING")
        now = monotonic()
        while self._calls and now - self._calls[0] >= 60:
            self._calls.popleft()
        if len(self._calls) >= _CALLS_PER_MINUTE:
            raise FeedError("RATE_LIMITED")
        self._calls.append(now)
        deadline = self._clock() + timedelta(seconds=3)
        try:
            request = AllowedRequest.for_adapter(
                "alpaca",
                "/v2/stocks/quotes/latest" if history is None else "/v2/stocks/quotes",
                host=MARKET_DATA_HOST,
                accepted_content_types=("application/json",),
                query={
                    "symbols": self._symbol,
                    "currency": "USD",
                    "feed": "iex",
                    **(history or {}),
                },
            )
            client = self._factory(_POLICY, clock=self._clock, run_deadline=deadline)
            response = client.request(
                request,
                deadline,
                provider_credentials=(key.get_secret_value(), secret.get_secret_value()),
            )
        except (OSError, ValueError):
            raise FeedError("DISCONNECTED") from None
        if response.status_code == 401:
            raise FeedError("AUTH_FAILED")
        if response.status_code == 403:
            raise FeedError("PERMISSION_DENIED")
        if response.status_code == 429:
            raise FeedError("RATE_LIMITED")
        if response.status_code != 200:
            raise FeedError("DISCONNECTED")
        try:
            reply = json.loads(response.content, parse_float=Decimal, object_pairs_hook=_object)
            if not isinstance(reply, dict) or set(reply) - {
                "quotes",
                "next_page_token",
                "currency",
                "feed",
            }:
                raise FeedError("INVALID_QUOTE")
            if reply.get("feed", "iex") != "iex" or reply.get("currency", "USD") != "USD":
                raise FeedError("WRONG_FEED")
            quotes = reply.get("quotes")
            if not quotes:
                raise FeedError("HISTORY_INCOMPLETE" if history else "INVALID_QUOTE")
            if not isinstance(quotes, dict) or set(quotes) != {self._symbol}:
                raise FeedError("WRONG_INSTRUMENT")
            data = quotes[self._symbol]
            if history is None:
                if reply.get("next_page_token") is not None:
                    raise FeedError("INVALID_QUOTE")
                return Page((_Tick.model_validate(data).normalize(self._symbol),))
            token = reply.get("next_page_token")
            if "next_page_token" not in reply or (
                token is not None
                and (not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,512}", token))
            ):
                raise FeedError("HISTORY_INCOMPLETE")
            return Page(
                tuple(t.normalize(self._symbol) for t in _TICKS.validate_python(data, strict=True)),
                token,
            )
        except (ValueError, ArithmeticError, RecursionError):
            raise FeedError("INVALID_QUOTE") from None
