"""Keep synthetic runs after both Friday closes, with an advancing recording clock."""

from datetime import datetime, timedelta, timezone
from time import monotonic_ns
from unittest.mock import patch


def after_close(test_class):
    # A real weekday run between the earliest HK close and the full HK close
    # legitimately has stale prices. Fix only the fixture's clock, not the policy.
    start = monotonic_ns()
    friday = datetime(2026, 12, 11, 9, 15, tzinfo=timezone.utc)

    class SyntheticTime(datetime):
        @classmethod
        def now(cls, tz=None):
            t = friday + timedelta(microseconds=(monotonic_ns() - start) // 1000)
            return t.astimezone(tz) if tz else t.astimezone().replace(tzinfo=None)

    for module in (
        "scripts.cockpit_demo",
        "investment_ledger.app.ports",
        "investment_ledger.app.calendar",
        "investment_ledger.research_schema",
        "investment_ledger.research_recovery",
    ):
        test_class.enterClassContext(patch(module + ".datetime", SyntheticTime))
