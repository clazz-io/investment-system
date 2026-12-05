"""Synthetic policy, company disclosures and finite cash flows; no issuer data."""

import unittest
import json
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal as D
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from investment_ledger.app.ports import FixedClock
from investment_ledger.cli import main
from investment_ledger.db import connect, initialize
from investment_ledger.ids import sha256_bytes
from investment_ledger.macro_transmission import record_policy_event
from investment_ledger.policy_impact import conditional_value, freeze_judgment, load_frozen, review_judgment

SYMBOL = "000111.SZ"


class PolicyImpactTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.conn = connect(self.root / "test.db")
        self.addCleanup(self.conn.close)
        initialize(self.conn)
        self.clock = FixedClock(datetime(2025, 12, 1, tzinfo=timezone.utc))

        def receipt(name, owner, published):
            (self.root / name).write_bytes(name.encode())
            return dict(
                file=name,
                owner=owner,
                published=published,
                sha256=sha256_bytes(name.encode()),
                url="https://example.test/" + name,
                locator="synthetic",
            )

        self.old = receipt("old", SYMBOL, "2023-08-01")
        self.new = receipt("new", SYMBOL, "2024-08-01")
        notice = receipt("notice", "policy", "2024-02-15")
        terms = dict(
            notice="notice",
            rate_schedule="notice",
            notice_sha256=notice["sha256"],
            rate_schedule_sha256=notice["sha256"],
            rates=[".1", ".2"],
            rate_low=".1",
            rate_high=".2",
            origin="X",
            codes=["99999999"],
            description="synthetic goods",
            instrument="duty",
            end_exclusive="2025-02-16",
        )
        self.event = dict(
            event_id="test-event",
            known_at="2025-01-01T00:00:00Z",
            announced_at="2024-02-15T08:00:00Z",
            effective_at="2024-02-16T00:00:00+08:00",
            category="trade",
            direction="unclear",
            stage="decision",
            expected_status="unknown",
            issuer="synthetic",
            verification_status="verified",
            source_name="notice",
            affected_sectors=["example"],
            evidence=terms,
        )
        record_policy_event(self.conn, self.event)
        self.row = dict(
            source="old",
            start="2023-01-01",
            end="2023-06-30",
            product="P",
            basis="main",
            currency="CNY",
            revenue="100",
            cost="60",
        )
        node = dict(
            product="P", source="old", hypothesis="conditional", test="check report", gaps="origin unknown"
        )
        self.case = dict(
            symbol=SYMBOL,
            cutoff="2024-02-15",
            event_id="test-event",
            sources={"old": self.old, "notice": notice},
            channels={"import_cost": node, "domestic_substitution": node},
            baseline=[self.row],
            customs_exposure=None,
        )
        self.later = dict(
            symbol=SYMBOL,
            event_ids=["test-event"],
            sources={"new": self.new},
            signals=[],
            financials=[
                self.row | dict(source="new", start="2024-01-01", end="2024-06-30", revenue="108", cost="72")
            ],
        )
        self.stress = dict(
            symbol=SYMBOL,
            event_id="test-event",
            origin="X",
            goods_meet_description=True,
            code="99999999",
            rate=".1",
            discount_rate="0",
            cash_tax_rate=".2",
            importer_burden="1",
            price_recovery="0",
            substitute_gross_margin=".3",
            periods=[
                dict(
                    date="2024-06-30",
                    customs_value_cny="1000",
                    fraction_sold=".6",
                    incremental_domestic_sales_cny="0",
                    other_net_reinvestment_cny="0",
                    incremental_opex_cny="0",
                ),
                dict(
                    date="2025-06-30",
                    customs_value_cny="0",
                    fraction_sold="1",
                    incremental_domestic_sales_cny="0",
                    other_net_reinvestment_cny="0",
                    incremental_opex_cny="0",
                ),
            ],
        )

    def freeze(self, case=None):
        return freeze_judgment(self.conn, case or self.case, self.root, self.clock)

    def test_freeze_records_real_time_is_immutable_and_idempotent(self):
        f = self.freeze()
        self.assertEqual(f, self.freeze())
        self.assertTrue(f["recorded_at"].startswith("2025-12-01"))
        self.assertNotIn("new", f["judgment"]["sources"])
        self.assertIsNone(f["judgment"]["customs_exposure"])
        with self.assertRaisesRegex(ValueError, "conflict"):
            self.freeze(self.case | {"baseline": []})
        self.assertEqual(load_frozen(self.conn, f["freeze_id"]), (f["judgment"], f["receipt"]))
        with self.assertRaises(ValueError):
            load_frozen(self.conn, "other")

    def test_publication_and_issuer_boundary(self):
        for override in (
            {"sources": self.case["sources"] | {"new": self.new}},
            {"sources": self.case["sources"] | {"old": self.old | {"owner": "other"}}},
            {"cutoff": "2024-02-16"},
            {"event_id": "missing"},
            {"channels": {}},
            {"baseline": [self.row, self.row]},
            {"baseline": [self.row | {"currency": "USD"}]},
            {"customs_exposure": {"source": "old", "origin": "X", "code": "00000000"}},
        ):
            with self.subTest(override=override), self.assertRaises(ValueError):
                self.freeze(self.case | override)
        (self.root / "old").write_text("revised")
        with self.assertRaisesRegex(ValueError, "digest"):
            self.freeze()

    def test_review_changes_and_unidentified_attribution(self):
        f = self.freeze()["judgment"]

        def review(later, cut="2024-09-01"):
            return review_judgment(f, later, self.root, cut)

        measured = review(self.later)
        row = measured["financials"][0]
        self.assertEqual(row["delta_yoy"]["gross"], -4)
        self.assertEqual(row["period_relation"], "mixed")
        self.assertIsNone(measured["attributable_value_cny"])
        for key, val in (("cost", None), ("basis", "different"), ("start", "2024-04-01")):
            obs = review(self.later | {"financials": [self.later["financials"][0] | {key: val}]})[
                "financials"
            ][0]
            self.assertIsNone(obs["delta_yoy"]["gross"])
        for alt, cut in (
            (self.later, "2024-07-01"),
            (self.later | {"symbol": "other"}, "2024-09-01"),
            (self.later | {"event_ids": ["other"]}, "2024-09-01"),
        ):
            with self.assertRaises(ValueError):
                review(alt, cut)
        evidence = dict(
            metric="cost",
            event_id="test-event",
            basis="issuer_quantified_policy_effect",
            end="2024-06-30",
            locator="note 7",
            scope="P",
            source="new",
            delta_cny="2",
        )
        product_review = review(self.later | {"attributions": [evidence]})
        self.assertIsNone(product_review["attributable_cost_cny"])
        self.assertEqual(product_review["direct_disclosures"], [evidence])
        with self.assertRaises(ValueError):
            review(self.later | {"attributions": [evidence | {"basis": "segment_grew"}]})

    def group_observation(self):
        period = dict(start="2024-04-01", end="2024-06-30")
        row = self.later["financials"][0] | period | dict(
            scope="consolidated", product="全部业务", basis="合并报表"
        )
        evidence = dict(
            **period, metric="gross", event_id="test-event", basis="issuer_quantified_policy_effect",
            scope="consolidated", policy_products=["P"], statement_basis="合并报表",
            locator="group note 3", source="new", delta_cny="100",
        )
        return row, evidence

    def test_foreign_division_amount_stays_in_source_detail_through_cli(self):
        frozen = self.freeze()
        row, evidence = self.group_observation()
        legacy = {k: evidence[k] for k in ("metric", "end", "event_id", "basis", "source", "delta_cny")}
        legacy.update(scope="foreign division only", locator="foreign division note")
        path = self.root / "review.json"
        path.write_text(json.dumps(self.later | {"financials": [row], "attributions": [legacy]}))
        out = StringIO()
        with redirect_stdout(out):
            code = main(["research", "policy-review", "--db", str(self.root / "test.db"),
                         "--freeze-id", frozen["freeze_id"], "--input", str(path),
                         "--originals", str(self.root), "--as-of", "2024-09-01"])
        self.assertEqual(code, 0)
        result = json.loads(out.getvalue())
        self.assertIsNone(result["attributable_gross_cny"])
        self.assertEqual(result["direct_disclosures"], [legacy])
        self.assertEqual(result["attribution"], "issuer_quantified_scoped_only")
        self.assertEqual(result["attribution_checks"][0]["status"], "scope_not_consolidated")
        self.assertEqual(result["freeze_receipt"], frozen["receipt"])

    def test_consolidated_total_is_scoped_to_source_policy_products_and_statement_period(self):
        f = self.freeze()["judgment"]
        row, evidence = self.group_observation()
        def review(rows, attributions):
            return review_judgment(f, self.later | dict(financials=rows, attributions=attributions),
                                   self.root, "2024-09-01")
        for metric in ("cost", "gross", "value"):
            with self.subTest(metric=metric):
                item = evidence | dict(metric=metric, delta_cny="0" if metric == "value" else "-100")
                result = review([row], [item])
                self.assertEqual(result[f"attributable_{metric}_cny"], D(item["delta_cny"]))
                self.assertEqual(result["group_attribution_period"], dict(start=row["start"], end=row["end"]))
        cases = (
            ([row], {"policy_products": ["another product"]}),
            ([row], {"policy_products": None}),
            ([row], {"statement_basis": "单体报表"}),
            ([row], {"start": "2024-05-01"}),
            ([row], {"start": None}),
            ([row | {"scope": "overseas segment"}], {}),
            ([row | {"start": "2024-01-01"}], {"start": "2024-01-01"}),
        )
        for financials, override in cases:
            with self.subTest(override=override, row=financials[0]):
                item = evidence | override
                result = review(financials, [item])
                self.assertIsNone(result["attributable_gross_cny"])
                self.assertEqual(result["direct_disclosures"], [item])
                self.assertNotEqual(result["attribution_checks"][0]["status"], "group_total")

    def test_distinct_scopes_and_periods_never_sum_or_overwrite_group_amounts(self):
        f = self.freeze()["judgment"]
        row, group = self.group_observation()
        overseas = group | dict(scope="foreign division", delta_cny="80")
        domestic = group | dict(scope="domestic division", delta_cny="20")
        def review(rows, attributions):
            return review_judgment(f, self.later | dict(financials=rows, attributions=attributions),
                                   self.root, "2024-09-01")
        partial = review([row], [overseas, domestic])
        self.assertIsNone(partial["attributable_gross_cny"])
        combined = review([row], [overseas, group, domestic])
        self.assertEqual(combined["attributable_gross_cny"], 100)
        self.assertEqual(combined["direct_disclosures"], [overseas, group, domestic])
        for items in ([group, group | dict(delta_cny="90", locator="second group note")],
                      [group, group | dict(start="2024-05-01", metric="cost")]):
            result = review([row, row | {"start": "2024-05-01"}], items)
            self.assertIsNone(result["attributable_gross_cny"])
            self.assertIsNone(result["attributable_cost_cny"])
            self.assertEqual(result["direct_disclosures"], items)

    def test_superseded_policy_cannot_supply_headline_attribution(self):
        frozen = self.freeze()["judgment"]
        row, item = self.group_observation()
        later = self.later | dict(financials=[row], attributions=[item],
            sources=self.later["sources"] | {"new-policy": self.new | dict(owner="policy", published="2024-04-01")},
            supersession=dict(source="new-policy", effective="2024-04-02", replaces_event_id="test-event"))
        report = review_judgment(frozen, later, self.root, "2024-09-01")
        self.assertIsNone(report["attributable_gross_cny"])
        self.assertEqual(report["direct_disclosures"], [item])

    def test_financial_comparison_requires_same_statement_scope(self):
        group = self.row | dict(scope="consolidated")
        frozen = self.freeze(self.case | {"baseline": [group]})["judgment"]
        current = self.later["financials"][0]
        rows = [current | {"scope": "consolidated"}, current | {"scope": "foreign division"}]
        report = review_judgment(frozen, self.later | {"financials": rows}, self.root, "2024-09-01")
        self.assertEqual(report["financials"][0]["delta_yoy"]["gross"], -4)
        self.assertIsNone(report["financials"][1]["delta_yoy"]["gross"])

    def test_headlines_cannot_mix_different_consolidated_reporting_bases(self):
        frozen = self.freeze()["judgment"]
        row, gross = self.group_observation()
        alternate = "重述合并口径"
        rows = [row, row | dict(basis=alternate)]
        items = [gross, gross | dict(metric="cost", statement_basis=alternate, delta_cny="7")]
        report = review_judgment(frozen, self.later | dict(financials=rows, attributions=items),
                                 self.root, "2024-09-01")
        self.assertIsNone(report["attributable_gross_cny"])
        self.assertIsNone(report["attributable_cost_cny"])

    def test_successor_closes_the_prior_window_only_in_review(self):
        f = self.freeze()["judgment"]
        successor = {"replaces_event_id": "test-event", "source": "notice2", "effective": "2024-04-01"}
        obs = self.later | {
            "sources": self.later["sources"]
            | {"notice2": self.new | {"owner": "policy", "published": "2024-03-30"}},
            "supersession": successor,
            "financials": [self.later["financials"][0] | {"start": "2024-04-01"}],
        }
        report = review_judgment(f, obs, self.root, "2024-09-01")
        self.assertEqual(report["financials"][0]["period_relation"], "after_window")
        self.assertEqual(f["terms"]["end_exclusive"], "2025-02-16")
        with self.assertRaisesRegex(ValueError, "superseding"):
            review_judgment(
                f, obs | {"supersession": successor | {"replaces_event_id": "other"}}, self.root, "2024-09-01"
            )

    def test_lagged_cost_tax_and_discount(self):
        f = self.freeze()["judgment"]
        r = conditional_value(f, self.stress)
        self.assertEqual([x["incremental_cost"] for x in r["periods"]], [60, 40])
        self.assertEqual([x["incremental_fcff"] for x in r["periods"]], [-88, 8])
        self.assertEqual(r["incremental_enterprise_value_cny"], -80)
        discounted = conditional_value(f, self.stress | {"discount_rate": ".1"})
        self.assertAlmostEqual(
            discounted["incremental_enterprise_value_cny"], (-88 + 8 / D("1.1")) / D("1.1") ** (D(136) / 365)
        )
        s = deepcopy(self.stress)
        s["periods"][0]["incremental_domestic_sales_cny"] = "100"
        self.assertEqual(conditional_value(f, s)["incremental_enterprise_value_cny"], -56)
        s["periods"][0]["incremental_opex_cny"] = "5"
        costed = conditional_value(f, s)
        self.assertEqual(costed["incremental_enterprise_value_cny"], -60)
        self.assertEqual(
            costed["periods"][0]["incremental_gross"] - costed["periods"][0]["incremental_ebit"], 5
        )
        self.assertEqual(
            conditional_value(f, self.stress | {"price_recovery": "1"})["incremental_enterprise_value_cny"], 0
        )

    def test_scope_term_and_deposit_guards(self):
        f = self.freeze()["judgment"]
        for change in (
            {"rate": ".15"},
            {"origin": "other"},
            {"code": "00000000"},
            {"symbol": "other"},
            {"goods_meet_description": False},
            {"event_id": "other"},
            {"periods": []},
            {"periods": self.stress["periods"][:1]},
            {"periods": [self.stress["periods"][0] | {"date": "2025-02-16"}]},
            {"periods": [self.stress["periods"][0] | {"date": "2024-02-15"}]},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                conditional_value(f, self.stress | change)
        with self.assertRaisesRegex(ValueError, "deposit"):
            conditional_value(f | {"terms": f["terms"] | {"instrument": "deposit"}}, self.stress)
