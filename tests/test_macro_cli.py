from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from contextlib import redirect_stderr, redirect_stdout

from investment_ledger.app.ports import Actor, FixedClock
from investment_ledger.cli import main
from investment_ledger.db import connect, initialize
from investment_ledger.macro_data import ingest_observations
from investment_ledger.macro_transmission import evaluate_transmission


class MacroCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "ledger.sqlite3"
        conn = connect(self.db)
        initialize(conn)
        ingest_observations(
            conn,
            FixedClock(datetime(2026, 10, 25, tzinfo=timezone.utc)),
            Actor("cli-test"),
            "US_10Y",
            [{
                "period_end": "2026-10-20",
                "revision": 0,
                "value": "4.25",
                "published_at": "2026-10-20T08:00:00+00:00",
                "known_at": "2026-10-20T09:00:00+00:00",
                "source_record_id": "cli-us10y",
                "source_name": "synthetic",
                "unit": "percent",
                "verification_status": "verified",
            }],
        )
        conn.close()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(list(args))
        return code, stdout.getvalue(), stderr.getvalue()

    def test_macro_list_and_latest_are_canonical_json(self) -> None:
        code, output, error = self.run_cli("macro", "list", "--db", str(self.db), "--json")
        self.assertEqual(0, code, error)
        self.assertEqual("", error)
        listing = json.loads(output)
        self.assertIn("CN_CPI_HEADLINE", {item["series_id"] for item in listing["series"]})

        code, output, error = self.run_cli(
            "macro", "latest", "--db", str(self.db), "--series", "US_10Y",
            "--as-of", "2026-10-20", "--json",
        )
        self.assertEqual(0, code, error)
        latest = json.loads(output)
        self.assertEqual("4.25", latest["observations"][0]["value"])

    def test_macro_state_and_transmission_are_read_models(self) -> None:
        code, output, error = self.run_cli(
            "macro", "state", "--db", str(self.db), "--as-of", "2026-10-20", "--json"
        )
        self.assertEqual(0, code, error)
        self.assertIn("states", json.loads(output))
        code, output, error = self.run_cli(
            "macro", "transmission", "--db", str(self.db), "--market", "A_SHARE",
            "--as-of", "2026-10-20", "--json",
        )
        self.assertEqual(0, code, error)
        self.assertIn("edges", json.loads(output))

    def test_macro_json_error_has_stable_code(self) -> None:
        code, output, error = self.run_cli(
            "macro", "latest", "--db", str(self.db), "--series", "NOT_A_SERIES",
            "--as-of", "2026-10-20", "--json",
        )
        self.assertNotEqual(0, code)
        self.assertEqual("", error)
        self.assertEqual("macro_validation_failed", json.loads(output)["code"])


if __name__ == "__main__":
    unittest.main()
