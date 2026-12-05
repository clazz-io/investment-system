import json
import tempfile
import unittest
from pathlib import Path

from investment_ledger.app.uow import connect_readonly
from investment_ledger.db import connect, initialize
from investment_ledger.holdings import import_holdings_bytes
from investment_ledger.household_export import snapshot


class HouseholdExport(unittest.TestCase):
    def test_only_verified_valuations_reach_household(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "synthetic.sqlite3"
            conn = connect(path)
            try:
                initialize(conn)
                holdings = (
                    "证券名称,证券代码,可用数量,当前数量,成本价,市值价,市值,融资负债数量,融资负债金额,市场,股东账号\n虚构,600099,1,1,5,5,5,0,0,上海,SYN\n"
                ).encode()
                for i, meta in enumerate(
                    (
                        {},
                        {
                            "currency": "USD",
                            "valuation_at": "2020-01-02T15:00:00+08:00",
                        },
                        {
                            "currency": "CNY",
                            "valuation_at": "2020-01-03T15:00:00+08:00",
                        },
                    ),
                    1,
                ):
                    summary = {
                        "cash": 10,
                        "debt": 3,
                        "stock_market_value": 5,
                        "net_asset": 12,
                        "state_verified": True,
                        "maintenance_ratio": 2,
                        **meta,
                    }
                    import_holdings_bytes(
                        conn,
                        "synthetic",
                        "gf",
                        "test.csv",
                        holdings,
                        f"2020-01-0{i}",
                        summary_bytes=json.dumps(summary).encode(),
                    )
            finally:
                conn.close()
            reader = connect_readonly(path)
            try:
                for day, reason in (
                    ("2020-01-01", "valuation_time_unverified"),
                    ("2020-01-02", "currency_unverified_or_unsupported"),
                    ("2020-01-04", "stale_valuation"),
                ):
                    s = snapshot(reader, "synthetic", "broker", day, 1)["snapshot"]
                    self.assertIn(reason, s["reason_codes"])
                    self.assertIsNone(s["net_asset_minor"])
                s = snapshot(reader, "synthetic", "broker", "2020-01-03", 1)["snapshot"]
                self.assertEqual(
                    (
                        s["cash_minor"],
                        s["securities_market_value_minor"],
                        s["debt_minor"],
                        s["net_asset_minor"],
                    ),
                    (1000, 500, 300, 1200),
                )
            finally:
                reader.close()
