from datetime import datetime, timezone

import pytest

from daily_digest_desk import store as store_module
from daily_digest_desk.models import Event
from daily_digest_desk.store import Store


@pytest.fixture
def store():
    with Store(":memory:") as s:
        yield s


def make_event(id: str = "edgar:1", ticker: str = "AAPL", day: int = 1, **kw) -> Event:
    return Event(
        id=id,
        source=kw.pop("source", "edgar"),
        kind=kw.pop("kind", "8-K"),
        ticker=ticker,
        occurred_at=datetime(2026, 10, day, 20, 0, tzinfo=timezone.utc),
        title=kw.pop("title", f"{ticker} event {id}"),
        url=kw.pop("url", "https://example.test"),
        **kw,
    )


def freeze_clock(monkeypatch, when):
    """From here on in the test, the store's "now" (its inserted_at) is `when`."""

    class FrozenClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return when

    monkeypatch.setattr(store_module, "datetime", FrozenClock)


def add_at(store, monkeypatch, when, events):
    """store.add(events), with inserted_at = `when` instead of the real now."""
    freeze_clock(monkeypatch, when)
    return store.add(events)


@pytest.fixture(autouse=True)
def no_tagged_values_from_sec(monkeypatch):
    """summarize_checked looks up a company's tagged numbers on SEC when a summary
    has a bare amount ("$1,150,000"). No test reaches SEC: by default they can't be
    had (None), and the unit check is skipped. Tests of it replace this."""
    monkeypatch.setattr(
        "daily_digest_desk.reasoning.summarize.tagged_values", lambda ticker, filed: None,
    )
