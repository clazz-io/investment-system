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

    def test_position_debt_is_a_lower_bound_on_account_debt(self):
        day = "2020-03-31"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "synthetic.db"
            conn = connect(path)
            try:
                initialize(conn)
                positions = (
                    "证券名称,证券代码,可用数量,当前数量,成本价,市值价,市值,融资负债数量,融资负债金额,市场,股东账号\n"
                    "虚构甲,600099,1,1,50,50,50,1,30,上海,SYN\n"
                    "虚构乙,600098,1,1,50,50,50,1,20,上海,SYN\n"
                ).encode()
                for debt in (0, 40, 50, 60):
                    alias = f"demo{debt}"
                    summary = dict(
                        cash=10,
                        debt=debt,
                        stock_market_value=100,
                        net_asset=110 - debt,
                        state_verified=True,
                        maintenance_ratio=2,
                        currency="CNY",
                        valuation_at=day + "T15:00:00+08:00",
                    )
                    import_holdings_bytes(
                        conn,
                        alias,
                        "gf",
                        "test.csv",
                        positions,
                        day,
                        summary_bytes=json.dumps(summary).encode(),
                    )
                    exported = snapshot(conn, alias, "broker", day, 1)["snapshot"]
                    if debt < 50:
                        self.assertIn(
                            "components_do_not_reconcile", exported["reason_codes"]
                        )
                        self.assertIsNone(exported["net_asset_minor"])
                    else:
                        self.assertEqual(
                            exported["net_asset_minor"], (110 - debt) * 100
                        )
                conn.execute(
                    "UPDATE import_batches SET imported_at='2999-01-01T00:00:00Z'"
                )
                envelope = snapshot(conn, "demo60", "broker", day, 2)
                self.assertIn(
                    "valuation_time_unverified", envelope["snapshot"]["reason_codes"]
                )
                self.assertLess(envelope["snapshot"]["known_at"], "2999")
            finally:
                conn.close()
