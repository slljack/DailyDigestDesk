"""Tests for xbrl_facts: no network. A fake company stands in for edgartools."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from daily_digest_desk.ingestion import xbrl_facts
from daily_digest_desk.ingestion.xbrl_facts import latest_report, tagged_values, values_of


# --- values_of: the numbers among fact values ---------------------------------------

def test_values_are_numbers_without_their_sign():
    # CleanSpark's loss on bitcoin is tagged as a negative gain.
    assert values_of(["-116250000", "1150000000", "0.05"]) == {
        Decimal("116250000"), Decimal("1150000000"), Decimal("0.05"),
    }


@pytest.mark.parametrize("text", ["CleanSpark, Inc.", "2026-09-30", "true", "", None, "NaN", "Infinity"])
def test_a_fact_that_isnt_an_amount_is_skipped(text):
    assert values_of([text, "650000000"]) == {Decimal("650000000")}


def test_the_same_amount_in_any_form_is_one_value():
    # Tagged for two periods, written two ways: one value in the set.
    assert values_of(["1150000000", "1150000000.0", 1150000000]) == {Decimal("1150000000")}


# --- a fake edgartools ----------------------------------------------------------------

class FakeReport:
    def __init__(self, form, filed, accession, values=(), has_xbrl=True):
        self.form, self.filing_date, self.accession_no = form, filed, accession
        self.values, self.has_xbrl = list(values), has_xbrl
        self.downloads = 0

    def xbrl(self):
        self.downloads += 1
        if not self.has_xbrl:
            return None
        frame = pd.DataFrame({"value": self.values})
        return type("Xbrl", (), {"facts": type("Facts", (), {"to_dataframe": lambda _: frame})()})()


@pytest.fixture
def reports(monkeypatch):
    """The fake company's 10-K and 10-Qs; tests add to the list."""
    class Reports(list):  # a list that can also hold `asked`
        pass

    found = Reports()
    asked = {}

    class FakeCompany:
        def get_filings(self, **kwargs):
            asked.update(kwargs)
            return list(found)

    monkeypatch.setattr(xbrl_facts, "_company", lambda ticker: FakeCompany())
    found.asked = asked  # what get_filings was called with
    return found


# --- latest_report: the newest annual or quarterly report by the filing's date ----------------------

def test_the_newest_report_on_or_before_the_date(reports):
    q2 = FakeReport("10-Q", date(2026, 5, 11), "q2")
    q3 = FakeReport("10-Q", date(2026, 8, 6), "q3")
    annual = FakeReport("10-K", date(2026, 11, 24), "k")
    reports += [annual, q2, q3]

    assert latest_report("CLSK", date(2026, 11, 24)) is annual  # filed the same day counts
    assert latest_report("CLSK", date(2026, 11, 23)) is q3      # the 10-K is later: not yet
    assert latest_report("CLSK", date(2026, 8, 5)) is q2


def test_no_report_by_the_date_is_none(reports):
    reports.append(FakeReport("10-K", date(2026, 11, 24), "k"))
    assert latest_report("CLSK", date(2026, 1, 1)) is None


def test_a_foreign_companys_20f_is_its_latest_report(reports):
    # NBIS files no 10-K or 10-Q: its yearly 20-F is the report, however old.
    annual = FakeReport("20-F", date(2026, 4, 30), "f")
    reports.append(annual)
    assert latest_report("NBIS", date(2026, 11, 12)) is annual


def test_only_annual_and_quarterly_reports_without_amendments_are_asked_for(reports):
    latest_report("CLSK", date(2026, 11, 24))
    assert reports.asked["form"] == ["10-K", "10-Q", "20-F", "40-F"]
    assert reports.asked["amendments"] is False


# --- tagged_values: fetched once, then read from its saved file -----------------------

def test_values_are_fetched_and_saved(reports, tmp_path):
    annual = FakeReport("10-K", date(2026, 11, 24), "0001193125-26-476040", ["1150000000", "-116250000", "CleanSpark"])
    reports.append(annual)

    values = tagged_values("CLSK", date(2026, 11, 24), directory=tmp_path)

    assert values == {Decimal("1150000000"), Decimal("116250000")}
    saved = tmp_path / "0001193125-26-476040.json"
    assert json.loads(saved.read_text()) == ["116250000", "1150000000"]
    assert not list(tmp_path.glob("*.partial"))  # no side file left behind


def test_a_saved_report_isnt_downloaded_again(reports, tmp_path):
    annual = FakeReport("10-K", date(2026, 11, 24), "k", ["1150000000"])
    reports.append(annual)

    first = tagged_values("CLSK", date(2026, 11, 24), directory=tmp_path)
    second = tagged_values("CLSK", date(2026, 11, 30), directory=tmp_path)  # a later filing, same 10-K

    assert first == second == {Decimal("1150000000")}
    assert annual.downloads == 1


def test_a_new_report_gets_its_own_file(reports, tmp_path):
    reports.append(FakeReport("10-Q", date(2026, 8, 6), "q3", ["268651000"]))
    reports.append(FakeReport("10-K", date(2026, 11, 24), "k", ["1150000000"]))

    assert tagged_values("CLSK", date(2026, 8, 6), directory=tmp_path) == {Decimal("268651000")}
    assert tagged_values("CLSK", date(2026, 11, 24), directory=tmp_path) == {Decimal("1150000000")}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["k.json", "q3.json"]


def test_a_failed_save_still_gives_the_numbers(reports, tmp_path, caplog):
    # A file where the folder should be: saving fails, the check still runs.
    blocked = tmp_path / "xbrl"
    blocked.write_text("not a folder")
    annual = FakeReport("10-K", date(2026, 11, 24), "k", ["1150000000"])
    reports.append(annual)

    assert tagged_values("CLSK", date(2026, 11, 24), directory=blocked) == {Decimal("1150000000")}
    assert "Couldn't save CLSK's tagged values" in caplog.text
    # Nothing saved, so the next call fetches again.
    assert tagged_values("CLSK", date(2026, 11, 24), directory=blocked) == {Decimal("1150000000")}
    assert annual.downloads == 2


def test_a_report_with_no_numbers_is_an_empty_set_not_none(reports, tmp_path):
    # Checked and nothing found is different from couldn't check.
    reports.append(FakeReport("10-K", date(2026, 11, 24), "k", ["CleanSpark"]))
    assert tagged_values("CLSK", date(2026, 11, 24), directory=tmp_path) == set()


# --- couldn't check: None, logged, nothing saved ---------------------------------------

def test_no_report_means_none(reports, tmp_path, caplog):
    assert tagged_values("CLSK", date(2026, 11, 24), directory=tmp_path) is None
    assert "No 10-K, 10-Q, 20-F or 40-F for CLSK" in caplog.text
    assert not list(tmp_path.iterdir())


def test_a_report_without_xbrl_means_none(reports, tmp_path, caplog):
    reports.append(FakeReport("10-Q", date(2026, 8, 6), "q3", has_xbrl=False))
    assert tagged_values("CLSK", date(2026, 11, 24), directory=tmp_path) is None
    assert "has no XBRL" in caplog.text
    assert not list(tmp_path.iterdir())


def test_sec_unreachable_means_none(monkeypatch, tmp_path, caplog):
    def unreachable(ticker):
        raise ConnectionError("SEC is down")

    monkeypatch.setattr(xbrl_facts, "_company", unreachable)
    assert tagged_values("CLSK", date(2026, 11, 24), directory=tmp_path) is None
    assert "SEC is down" in caplog.text
