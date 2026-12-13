"""Synthetic company review, including restatements and saved A/H runs."""

import unittest
from decimal import localcontext

from investment_ledger.app.queries.cockpit import company
from investment_ledger.app.queries.company_review import company_review
from investment_ledger.research_store import Book
from scripts.cockpit_demo import now
from tests.test_valuation_dependencies import ResearchCase
from tests.test_web import WEB_DEPS_AVAILABLE


class CompanyReview(ResearchCase):
    def profile(self, at=None, security=None):
        book = Book(self.c, at or now())
        changes = self.c.total_changes
        profile = company(book, security or self.a["security_id"])
        self.assertEqual(changes, self.c.total_changes)
        return profile

    def watch(self, **changes):
        p = self.fixture(16)
        h = dict(
            key="margin",
            claim="保持毛利率",
            falsifier="连续下降需复核",
            materiality="high",
            metric_id="gross_margin",
            threshold="0.400000000000000001",
            operator="lt",
            threshold_unit="ratio",
            scope="consolidated",
            period_type="annual",
            comparison_basis="reported_level",
            confirmation_count=2,
            review_cadence="quarterly",
        )
        p["hypotheses"] = [dict(h, **changes)]
        p["sources"][0]["key"] = "margin"
        return self.save("thesis-import", dict(p, headline="并行假设", formed_at=now()))

    def facts(self, year, values, **overrides):
        p = dict(
            self.fixture(8),
            period_start=f"{year}-01-01",
            period_end=f"{year}-12-31",
            locator=f"合成表 {year}",
            values=values,
        )
        return self.save("facts-import", dict(p, **overrides))

    def track(self, at=None):
        review = self.profile(at)["review"]
        return next(t for t in review["tracking"] if t["hypothesis"]["key"] == "margin")

    def test_pinned_primary_counterexample_and_market_do_not_follow_newest_thesis(self):
        old = self.profile(self.summary["before"])["review"]
        self.assertEqual(self.summary["primary"], old["primary"]["ref"])
        self.assertEqual(old["primary"], old["latest_primary"])
        self.assertFalse(old["counterexamples"])
        self.watch()
        self.save("valuation-run", dict(self.fixture(17), historical=True))
        self.save("valuation-run", dict(self.fixture(14), as_of=now()))
        review = self.profile()["review"]
        self.assertEqual(old["valuation"]["run_ref"], review["valuation"]["run_ref"])
        self.assertEqual("supported", review["primary"]["status"])
        self.assertEqual("challenged", review["latest_primary"]["status"])
        self.assertEqual([review["latest_primary"]], review["counterexamples"])
        self.assertIn("thesis_review_required", review["valuation"]["limitations"])
        self.assertFalse(review["valuation"]["usable"])
        self.assertEqual("CNY", review["valuation"]["currency"])
        other = self.profile(security=self.h["security_id"])["review"]["valuation"]
        self.assertEqual("HKD", other["currency"])
        self.assertNotEqual(review["valuation"]["prices"], other["prices"])
        self.assertEqual(old, self.profile(self.summary["before"])["review"])

    def test_missing_or_withdrawn_l2_cannot_promote_a_thesis(self):
        at = Book(self.c, now()).exact(self.summary["primary"])["recorded_at"]
        first = self.profile(at)["review"]
        self.assertIsNone(first["primary"])
        self.assertFalse(first["valuation"]["prices"])
        run = self.profile()["review"]["valuation"]["run_ref"]
        self.save("valuation-review", dict(run_id=run["object_id"], outcome="withdrawn", note="撤回"))
        review = self.profile()["review"]
        self.assertIsNone(review["primary"])
        self.assertIn("withdrawn", review["valuation"]["limitations"])
        self.assertTrue(review["counterexamples"])

    def test_comparisons_keep_frozen_runs_and_default_to_last_two_nonhistorical(self):
        original = self.profile()["review"]["valuation"]
        historical = self.save("valuation-run", dict(self.fixture(17), historical=True))
        p = dict(
            self.fixture(16),
            thesis_id=self.summary["primary"]["object_id"],
            base_version=2,
            headline="复核经营驱动",
            reason="补充依据",
            formed_at=now(),
        )
        third = self.save("thesis-import", p)
        new = self.fixture(17)
        new["assumptions"].update(formed_at=now(), historical_difference="修改基准情景")
        new["assumptions"]["cases"]["base"]["fcff"] = ["210"] * 3
        current = self.save("valuation-run", dict(new, primary_thesis_ref=third, as_of=now()))
        review = self.profile()["review"]
        self.assertEqual(third, review["primary"]["ref"])
        self.assertFalse(review["counterexamples"])
        groups = {g["kind"]: g for g in review["comparisons"]}
        theses = groups["thesis"]["versions"]
        self.assertEqual([1, 2, 3], [v["ref"]["version"] for v in theses])
        self.assertIn("volume fell", theses[1]["reason"])
        comparison = groups["valuation"]
        first, past, last = comparison["versions"]
        self.assertEqual(
            [original["run_ref"], historical, current], [first["ref"], past["ref"], last["ref"]]
        )
        self.assertEqual(first["key"], comparison["left"])
        self.assertEqual(last["key"], comparison["right"])
        self.assertIn("修改基准情景", last["reason"])
        self.assertEqual(original["prices"]["base"], first["fields"]["cases.base.fair_price"])
        self.assertNotEqual(
            first["fields"]["cases.base.fair_price"], last["fields"]["cases.base.fair_price"]
        )
        self.assertEqual(third, last["fields"]["primary"]["ref"])
        self.assertTrue(last["sources"])
        self.save("valuation-review", dict(run_id=current["object_id"], outcome="rejected", note="作废"))
        self.assertIsNone(self.profile()["review"]["primary"])

    def test_decimal_contiguous_annual_observations_and_pending_restatement(self):
        self.watch()
        ref = self.facts(2023, dict(revenue="10", cost="6"))
        self.verify(ref)
        before = now()
        with localcontext() as ctx:
            ctx.prec = 6
            t = self.track()
        self.assertEqual(2, t["streak"])
        self.assertEqual(["0.4", "0.4"], [o["value"] for o in t["observations"]])
        source = t["observations"][1]["sources"][0]
        self.assertEqual("合成表 2023", source["locator"])
        self.assertEqual(ref, source["fact_ref"])
        self.assertEqual("CNY", t["observations"][0]["currency"])
        self.assertEqual("2099-01-01", t["review_due"])
        new = self.facts(2023, dict(revenue="10", cost="1"), facts_id=ref["object_id"])
        pending = now()
        self.verify(new)
        self.assertEqual("0.9", self.track()["observations"][1]["value"])
        self.assertEqual(1, self.track()["streak"])
        unknown = self.track(pending)["observations"][1]
        self.assertIsNone(unknown["value"])
        self.assertIn("unverified", unknown["limitations"])
        self.assertEqual(t, self.track(before))
        self.assertEqual("supported", self.profile()["theses"][-1]["data"]["status"])

    def test_streak_stops_at_gap_incomparable_basis_and_conflict(self):
        self.watch()
        self.verify(self.facts(2022, dict(revenue="10", cost="9")))
        self.assertEqual("period_gap", self.track()["stop_reason"])
        self.verify(self.facts(2023, dict(revenue="10", cost="9"), revision_basis="restated"))
        self.assertEqual("incomparable", self.track()["stop_reason"])
        self.assertEqual(1, self.track()["streak"])
        self.verify(self.facts(2024, dict(cost="121")))
        t = self.track()
        self.assertIsNone(t["streak"])
        self.assertIsNone(t["observations"][0]["value"])
        self.assertIn("conflict", t["observations"][0]["limitations"])

    def test_zero_revenue_and_incompatible_report_do_not_hide_other_years(self):
        self.watch()
        self.verify(self.facts(2023, dict(revenue="0", cost="0")))
        self.verify(self.facts(2022, dict(revenue="1")))
        self.verify(self.facts(2022, dict(cost="0"), accounting_standard="another"))
        obs = self.track()["observations"]
        self.assertEqual(["0.4", None, None], [o["value"] for o in obs])
        self.assertIn("zero_revenue", obs[1]["limitations"])
        self.assertIn("incomparable", obs[2]["limitations"])

    def test_fcfe_dependencies_zero_currency_and_revoked_proof(self):
        self.watch(metric_id="fcfe", threshold_unit="amount", currency="CNY", threshold="0", operator="le")
        values = dict(
            operating_cash="10",
            capex="10",
            debt_cash_proceeds="0",
            debt_principal_cash_repaid="0",
            adjustments="0",
        )
        self.verify(self.facts(2023, values))
        self.verify(self.facts(2022, values, currency="HKD"))
        self.verify(self.facts(2021, values, policy="financing"))
        t = self.track()
        self.assertEqual(["70", "0", None, None], [o["value"] for o in t["observations"]])
        self.assertTrue(t["observations"][1]["hit"])
        self.assertIn("currency_mismatch", t["observations"][2]["limitations"])
        self.assertIn("cash_interest_paid", t["observations"][3]["missing"])
        before = now()
        self.verify(t["observations"][1]["sources"][0]["ref"], outcome="revoked")
        self.assertIsNone(self.track()["observations"][0]["value"])
        self.assertEqual(t, self.track(before))

    def test_no_annual_data_qualitative_and_cash_proxy(self):
        self.watch(
            metric_id="cash_after_capex",
            threshold_unit="amount",
            currency="CNY",
            threshold="50",
            operator="ge",
        )
        t = self.track()
        self.assertEqual("50", t["observations"][0]["value"])
        self.assertEqual(1, t["streak"])
        review = self.profile()["review"]
        self.assertTrue(any("qualitative" in r["limitations"] for r in review["tracking"]))
        profile = self.profile()
        book = Book(self.c, profile["as_of"])
        empty = company_review(book, dict(profile, facts=[]))
        self.assertIn("no_annual_facts", empty["tracking"][-1]["limitations"])

    @unittest.skipUnless(WEB_DEPS_AVAILABLE, "web extra")
    def test_version_pickers_show_selected_pair_changes_originals_and_local_links(self):
        from fastapi.testclient import TestClient

        from investment_ledger.web.app import create_app

        ref = self.facts(2023, dict(revenue="10", cost="5"))
        self.verify(ref)
        for n in (6, 7):
            self.verify(
                self.facts(
                    2023, dict(revenue="10", cost=str(n)), facts_id=ref["object_id"], reason=f"修订依据 {n}"
                )
            )
        self.watch()
        self.save("valuation-run", dict(self.fixture(17), historical=True))
        profile = self.profile()
        review = profile["review"]

        def session(write):
            app = create_app(
                db_path=self.path, bootstrap_token="fixture", read_only=not write, research_write=write
            )
            client = self.enterContext(TestClient(app, base_url="https://127.0.0.1:8787"))
            client.post("/api/v1/session", json={"token": "fixture"}).raise_for_status()
            return client

        path = "/research/companies/" + self.a["security_id"]
        reader = session(False)

        def render(**params):
            return reader.get(path, params={"as_of": profile["as_of"], **params}).raise_for_status().text

        page = render()
        for title in (
            "经营假设跟踪",
            "主逻辑",
            "重大反例",
            "每股估值区间",
            "逻辑对照",
            "财务对照",
            "估值对照",
            "合成表 2023",
            "上次",
            "本期",
            "复核日",
        ):
            self.assertIn(title, page)
        self.assertNotIn("/research/workbench", page)
        url = "/research/workbench?security=" + self.a["security_id"]
        writer = session(True)
        writable = writer.get(path).raise_for_status().text
        self.assertIn(url + '"', writable)
        run_id = review["valuation"]["run_ref"]["object_id"]
        self.assertIn(url + "&amp;run_id=" + run_id, writable)
        writer.get(url + "&run_id=" + run_id).raise_for_status()
        runs = next(g for g in review["comparisons"] if g["kind"] == "valuation")
        chosen = render(
            compare=runs["key"], left=runs["versions"][0]["key"], right=runs["versions"][1]["key"]
        )
        section = chosen.split('id="runs-L2"', 1)[1].split("</details>", 1)[0]
        self.assertIn("历史分析", section)
        self.assertIn("基准 · 每股内在价值", section)
        self.assertIn("经营驱动", section)
        self.assertIn("完整估值", section)
        group = next(g for g in review["comparisons"] if g["kind"] == "revision")
        versions = group["versions"]
        choice = dict(compare=group["key"], left=versions[0]["key"], right=versions[1]["key"])
        pair = render(**choice)
        section = pair.split('id="' + group["key"] + '"', 1)[1].split("</details>", 1)[0]
        self.assertIn("修订依据 6", section)
        self.assertNotIn("修订依据 7", section)
        self.assertIn("<mark>", section)
        self.assertIn("/research/sources/", section)
        self.assertIn("版本不可用", render(compare=group["key"], left="invalid", right="invalid"))
        past = render(as_of=self.summary["before"], **choice)
        self.assertIn("版本不可用", past)
        self.assertNotIn("合成表 2023", past)
        self.assertNotIn("修订依据", past)

    def test_optional_range_is_decimal_inclusive_and_missing_stays_unknown(self):
        from investment_ledger.app.errors import AppError

        for kwargs in (
            dict(expected_low="0.4"),
            dict(expected_high="0.1"),
            dict(expected_low="0.400000000000000001", expected_high="0.4"),
        ):
            with self.subTest(kwargs), self.assertRaises(AppError):
                self.watch(**kwargs)
        self.watch(expected_low="0.4", expected_high="0.45")
        for year, cost in ((2023, "65"), (2022, "45"), (2021, "55")):
            self.verify(self.facts(year, dict(revenue="100", cost=cost)))
        self.facts(2020, dict(revenue="100", cost="58"))
        observations = self.track()["observations"]
        self.assertEqual(
            ["within", "below", "above", "within", None], [o["range_position"] for o in observations]
        )
        self.assertIsNone(observations[-1]["value"])
