"""The numbers a company has tagged in its latest annual or quarterly report, for
the unit check.

A filing can write an amount in thousands without saying so: CleanSpark's shelf
registration (S-3ASR, Nov 24, 2026) lists "$1,150,000" of 2032 notes that are
really $1.15 billion, and states no unit anywhere. Its 10-K tags that same debt
as 1,150,000,000. XBRL always stores a number at full size, so when an amount
times 1,000 is tagged and the amount itself isn't, the unit was likely dropped.

An 8-K's own XBRL is only its cover page (name, address, dates: no dollar
amounts), so the numbers come from the company's newest annual or quarterly
report instead: a 10-K or 10-Q, or for a foreign company with no 10-Q, its yearly
20-F (40-F for some Canadian ones). Those are refreshed only once a year, so more
of a foreign company's amounts come out untagged; ones already in the report, like
existing notes, are still caught.

Only the numbers are kept, saved once per report in data/xbrl/<accession>.json:
the check only asks "is this number in there?", and the same report serves
every filing the company makes until its next one.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from edgar import Filing

from daily_digest_desk.ingestion.edgar import _company

log = logging.getLogger(__name__)

XBRL_DIR = Path("data/xbrl")
PERIODIC_FORMS = ["10-K", "10-Q", "20-F", "40-F"]


def values_of(raw: Iterable) -> set[Decimal]:
    """The numbers among XBRL fact values, without their sign. Text facts (a
    name, a date, "true") are skipped.

    Without the sign, because a loss can be tagged as a negative gain: CleanSpark
    tags its "loss of $116,250" (in thousands) as -116250000.

    Example: values_of(["-116250000", "CleanSpark, Inc.", "0.05"]) is
    {Decimal("116250000"), Decimal("0.05")}.
    """
    values = set()
    for value in raw:
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            continue  # not a number
        if number.is_finite():  # "NaN" and "Infinity" parse, but aren't amounts
            values.add(abs(number))
    return values


def latest_report(ticker: str, filed: date) -> Filing | None:
    """The newest annual or quarterly report (PERIODIC_FORMS) filed on or before
    `filed`, or None if there's none.

    On or before the date of the filing being checked, not today: an eval rerun
    next month then uses the same report the live run did. Amendments are left
    out: a 10-K/A is often only the part about directors and pay, with few numbers.
    """
    reports = [
        f for f in _company(ticker).get_filings(form=PERIODIC_FORMS, amendments=False)
        if f.filing_date <= filed
    ]
    return max(reports, key=lambda f: f.filing_date, default=None)


def tagged_values(ticker: str, filed: date, directory: Path = XBRL_DIR) -> set[Decimal] | None:
    """Every number tagged in the company's latest annual or quarterly report as of `filed`,
    without its sign. None if they can't be had (no such report, no XBRL, SEC
    unreachable): None means "couldn't check", not "nothing found".

    The first call for a report downloads its XBRL and saves the numbers in
    `directory`/<accession>.json; later calls read that file.
    """
    try:
        report = latest_report(ticker, filed)
        if report is None:
            log.warning("No 10-K, 10-Q, 20-F or 40-F for %s on or before %s: amounts can't be checked", ticker, filed)
            return None
        path = directory / f"{report.accession_no}.json"
        if path.exists():
            return {Decimal(v) for v in json.loads(path.read_text())}
        xbrl = report.xbrl()
        if xbrl is None:
            log.warning("%s %s %s has no XBRL: amounts can't be checked", ticker, report.form, report.accession_no)
            return None
        values = values_of(xbrl.facts.to_dataframe()["value"])
    except Exception as exc:  # SEC down, a changed edgartools: skip the check, don't stop the run
        log.warning("Couldn't get %s's tagged values as of %s: %s", ticker, filed, exc)
        return None

    # Written to a side file, then renamed: a run stopped mid-write can't leave a
    # half file that would be read as the report's numbers from then on.
    try:
        directory.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".partial")
        partial.write_text(json.dumps([str(v) for v in sorted(values)]))
        partial.replace(path)
    except OSError as exc:  # disk full, a folder it can't write: check now, fetch again next time
        log.warning("Couldn't save %s's tagged values to %s: %s", ticker, path, exc)
    return values
