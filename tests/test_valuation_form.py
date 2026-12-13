"""Synthetic local valuation form -> the same preview and commit as the CLI."""

import unittest
from html.parser import HTMLParser
from importlib.util import find_spec

from investment_ledger.app.commands.cockpit import command
from investment_ledger.app.errors import AppError
from investment_ledger.research_store import Book, canonical
from investment_ledger.web.valuation_form import valuation_options, valuation_payload
from scripts.cockpit_demo import now
from tests.test_valuation_dependencies import ResearchCase


class Controls(HTMLParser):
    """Read the editable defaults from the fragment as a browser would."""

    def __init__(self, html):
        super().__init__()
        self.fields = {}
        self.choices = {}
        self.active = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("input", "textarea", "select"):
            name = attrs["name"]
            if name in self.fields:
                raise AssertionError("duplicate form field")
            self.fields[name] = attrs.get("value", "")
            if tag != "input":
                self.active = name
            if tag == "select":
                self.choices[name] = []
        elif tag == "option" and self.active and "disabled" not in attrs:
            choices = self.choices[self.active]
            if not choices or "selected" in attrs:
                self.fields[self.active] = attrs["value"]
            choices.append(attrs["value"])

    def handle_data(self, data):
        if self.active and self.active not in self.choices:
            self.fields[self.active] += data

    def handle_endtag(self, tag):
        if tag in ("select", "textarea"):
            self.active = None


APPROVE = dict(terminal_normalized="yes", ordinary_equity_positive="yes", bridge_approved="yes")


class ValuationForm(ResearchCase):
    def setUp(self):
        super().setUp()
        self.before = Book(self.c, self.summary["before"])
        self.source = self.before.rows("run")[2]
        self.run_id = self.source["ref"]["object_id"]
        self.sid = self.source["data"]["security_id"]

    def render(self, book, run_id=None):
        from jinja2 import Environment, PackageLoader, StrictUndefined

        env = Environment(
            loader=PackageLoader("investment_ledger.web"), autoescape=True, undefined=StrictUndefined
        )
        html = env.get_template("valuation_form.html").render(
            valuation=valuation_options(book, self.sid, run_id), security=self.sid, run_id=run_id
        )
        self.assertNotRegex(html, r"(?i)<(?:/?form|script|button)\b|JSON")
        controls = Controls(html)
        self.assertFalse(set(controls.fields) & {"action", "security", "run_id", "csrf", "as_of"})
        return html, controls

    def test_l1_before_first_run_no_thesis_or_forecast_required(self):
        first = self.fixture(14)
        book = Book(self.c, first["as_of"])
        self.assertFalse(book.rows("run"))
        self.assertFalse(book.rows("thesis"))
        initial = self.c.total_changes
        options = valuation_options(book, self.sid)
        fields = dict(
            options["fields"],
            security=self.sid,
            analysis_level="L1",
            period=options["periods"][0]["value"],
            valuation_at=first["valuation_at"],
            review_note=first["review_note"],
            primary_thesis_ref="fake",
            as_of="fake",
            actor="fake",
            historical="true",
            computed_result="fake",
            base_fcff_1="99",
        )
        p = valuation_payload(book, fields)
        self.assertEqual(canonical(first), p)
        preview = command(self.c, "valuation-run", p)
        self.assertEqual("20", preview["computed_result"]["metrics"]["security_pe_basic"])
        self.assertEqual(initial, self.c.total_changes)

    def test_same_day_ttm_and_annual_are_distinct_and_l1_can_commit_alone(self):
        facts = dict(
            self.fixture(8),
            period_type="ttm",
            ttm_basis="four_comparable_quarters",
            values=dict(ordinary_profit="100", weighted_basic_shares="200"),
        )
        facts["quarters"] = [
            dict(
                facts,
                period_start="2024-" + start,
                period_end="2024-" + end,
                period_type="quarter",
                ordinary_profit="25",
            )
            for start, end in [
                ("01-01", "03-31"),
                ("04-01", "06-30"),
                ("07-01", "09-30"),
                ("10-01", "12-31"),
            ]
        ]
        self.verify(self.save("facts-import", facts))
        book = Book(self.c, now())
        sid = self.h["security_id"]
        options = valuation_options(book, sid)
        periods = {p["period_type"]: p["value"] for p in options["periods"]}
        self.assertNotEqual(periods["annual"], periods["ttm"])
        fields = dict(
            security=sid,
            analysis_level="L1",
            valuation_at=self.h["quote_at"],
            period=periods["ttm"],
            period_type="annual",
            review_note="核对滚动口径",
        )
        ref = self.save("valuation-run", valuation_payload(book, fields))
        run = Book(self.c, now()).exact(ref)["data"]
        self.assertEqual("ttm", run["result"]["period_type"])
        self.assertEqual("20", run["result"]["metrics"]["security_pe_basic"])
        self.assertNotIn("assumptions", run["snapshots"])

    def test_revoked_bridge_does_not_reuse_frozen_zero_or_block_independent_l1(self):
        self.save("thesis-import", dict(self.fixture(16), formed_at=now()))
        self.verify(self.before.get("facts", self.summary["facts_id"])["ref"], "revoked")
        book = Book(self.c, now())
        options = valuation_options(book, self.sid, self.run_id)
        self.assertIsNone(options["periods"][0]["amounts"]["debt"])
        self.assertEqual("0", options["fields"]["debt_amount"])
        fields = dict(
            options["fields"],
            security=self.sid,
            run_id=self.run_id,
            formed_at=book.at,
            primary_thesis=options["theses"][0]["value"],
            **APPROVE,
        )
        with self.assertRaises(ValueError):
            valuation_payload(book, fields)
        p = valuation_payload(book, dict(fields, analysis_level="L1"))
        result = command(self.c, "valuation-run", p)["computed_result"]
        self.assertEqual("0.4", result["metrics"]["gross_margin"])
        self.assertIsNone(result["metrics"]["security_pe_basic"])

    @unittest.skipUnless(find_spec("jinja2"), "web extra")
    def test_revoked_identity_disables_valuation_without_breaking_other_editors(self):
        source = self.source["data"]["identity"]["proof"]["subject_ref"]
        fields = dict(
            valuation_options(self.before, self.sid, self.run_id)["fields"],
            security=self.sid,
            analysis_level="L1",
        )
        self.verify(source, "revoked")
        current = Book(self.c, now())
        html, controls = self.render(current)
        self.assertIn("身份", html)
        self.assertFalse(controls.choices.get("primary_thesis"))
        with self.assertRaises(ValueError):
            valuation_payload(current, fields)

    @unittest.skipUnless(find_spec("jinja2"), "web extra")
    def test_rendered_frozen_runs_round_trip_cli_parameters(self):
        for index, fixture in ((0, 14), (2, 17)):
            run_id = self.before.rows("run")[index]["ref"]["object_id"]
            html, controls = self.render(self.before, run_id)
            self.assertIn("审核说明", html)
            self.assertIn("悲观", html)
            fields = dict(controls.fields, security=self.sid, run_id=run_id)
            if fixture == 17:
                for key in APPROVE:
                    self.assertFalse(fields[key])
                fields.update(APPROVE)
            p = valuation_payload(self.before, fields)
            self.assertEqual(canonical(dict(self.fixture(fixture), as_of=self.before.at)), p)
            self.assertEqual(
                command(self.c, "valuation-run", p)["computed_result"],
                self.before.rows("run")[index]["data"]["result"],
            )

    def test_cutoff_listing_and_thesis_changes_cannot_retarget_a_frozen_run(self):
        fields = dict(
            valuation_options(self.before, self.sid, self.run_id)["fields"],
            security=self.sid,
            run_id=self.run_id,
            **APPROVE,
        )
        for book, sid in (
            (self.before, self.h["security_id"]),
            (Book(self.c, self.fixture(14)["as_of"]), self.sid),
        ):
            with self.assertRaises(ValueError):
                valuation_options(book, sid, self.run_id)
            with self.assertRaises(ValueError):
                valuation_payload(book, dict(fields, security=sid))
        current = Book(self.c, now())
        latest = valuation_options(current, self.sid, self.run_id)
        self.assertFalse(latest["fields"].get("primary_thesis"))
        self.assertEqual("200", latest["fields"]["base_fcff_1"])
        with self.assertRaises(ValueError):
            valuation_payload(current, fields)

    def test_replacement_supported_thesis_needs_a_new_explicit_selection(self):
        original = self.source["data"]["primary_thesis_ref"]
        self.save(
            "thesis-import",
            dict(self.fixture(16), thesis_id=original["object_id"], base_version=2, formed_at=now()),
        )
        current = Book(self.c, now())
        options = valuation_options(current, self.sid, self.run_id)
        self.assertEqual([3], [r["version"] for r in options["theses"]])
        self.assertFalse(options["fields"].get("primary_thesis"))
        fields = dict(
            valuation_options(self.before, self.sid, self.run_id)["fields"],
            security=self.sid,
            run_id=self.run_id,
            formed_at=current.at,
            **APPROVE,
        )
        with self.assertRaises(ValueError):
            valuation_payload(current, fields)
        fields.update(primary_thesis=options["theses"][0]["value"])
        p = valuation_payload(current, fields)
        self.assertEqual(3, p["primary_thesis_ref"]["version"])
        self.assertIn("cases", command(self.c, "valuation-run", p)["computed_result"])

    def test_bridge_day_uses_shanghai_and_rejects_future_formation(self):
        fields = dict(
            valuation_options(self.before, self.sid, self.run_id)["fields"],
            security=self.sid,
            run_id=self.run_id,
            valuation_at="2025-01-02T16:00:00Z",
            measurement_date="forged",
            **APPROVE,
        )
        p = valuation_payload(self.before, fields)
        for item in p["assumptions"]["bridge"]:
            self.assertEqual("2025-01-03", item["measurement_date"])
        with self.assertRaises(ValueError):
            valuation_payload(self.before, dict(fields, formed_at="2099-01-01T00:00:00Z"))

    @unittest.skipUnless(find_spec("jinja2"), "web extra")
    def test_create_from_blank_then_edit_confirm_and_preserve_old_run(self):
        thesis = self.save("thesis-import", dict(self.fixture(16), formed_at=now(), headline="<b>合成</b>"))
        book = Book(self.c, now())
        initial = self.c.total_changes
        html, controls = self.render(book)
        self.assertIn("&lt;b&gt;合成&lt;/b&gt;", html)
        self.assertNotIn("<b>合成</b>", html)
        for name in ("primary_thesis", "base_fcff_1", "bear_wacc", "bull_g", "debt_amount"):
            self.assertEqual("", controls.fields[name])
        fields = dict(
            controls.fields,
            security=self.sid,
            run_id="",
            analysis_level="L2",
            period=controls.choices["period"][1],
            valuation_at=self.fixture(17)["valuation_at"],
            primary_thesis=controls.choices["primary_thesis"][1],
            formed_at=book.at,
            review_note="核对原件与假设",
            **APPROVE,
        )
        for key in (
            "rationale",
            "historical_difference",
            "invalidation",
            "capital_structure",
            "risk",
            "selection_reason",
            "operating_drivers",
            "lease_policy",
        ):
            fields[key] = "合成说明"
        for key, value in (("bear", "100"), ("base", "200"), ("bull", "300")):
            for year in (1, 2, 3):
                fields[f"{key}_fcff_{year}"] = value
            fields[key + "_wacc"] = "0.1"
            fields[key + "_g"] = "0"
            fields[key + "_rationale"] = "合成情景"
        for key in ("non_operating_assets", "debt", "minority", "other_senior_claims"):
            fields[key + "_value_basis"] = "book_proxy"
            fields[key + "_rationale"] = "合成依据"
            fields[key + "_sensitivity"] = "合成敏感性"
        fields.update(debt_value_basis="estimated_economic", debt_amount="1.25")
        self.assertTrue(set(fields) - {"security", "run_id"} <= controls.fields.keys())
        p = valuation_payload(book, dict(fields, primary_thesis_ref="forged", currency="HKD"))
        self.assertEqual(thesis, p["primary_thesis_ref"])
        self.assertEqual("CNY", p["assumptions"]["model_currency"])
        preview = command(self.c, "valuation-run", p)
        self.assertEqual("-1.25", preview["computed_result"]["bridge_net"])
        self.assertEqual(initial, self.c.total_changes)
        saved = command(self.c, "valuation-run", p, confirm=preview["confirmation_digest"], key="first")
        current = Book(self.c, now())
        run_id = saved["ref"]["object_id"]
        _, edit = self.render(current, run_id)
        self.assertEqual("1.25", edit.fields["debt_amount"])
        updated = dict(
            edit.fields,
            security=self.sid,
            run_id=run_id,
            base_fcff_1="201",
            formed_at=current.at,
            review_note="修订预测",
            **APPROVE,
        )
        new = self.save("valuation-run", valuation_payload(current, updated))
        after = Book(self.c, now())
        self.assertNotEqual(saved["ref"], new)
        for ref, expected in ((saved["ref"], "200"), (new, "201")):
            snap = after.exact(ref)["data"]["snapshots"]["assumptions"]
            self.assertEqual(expected, after.exact(snap)["data"]["cases"]["base"]["fcff"][0])

    def test_missing_untrusted_or_invalid_fields_do_not_become_approved_assumptions(self):
        fields = dict(
            valuation_options(self.before, self.sid, self.run_id)["fields"],
            security=self.sid,
            run_id=self.run_id,
            **APPROVE,
        )
        for change in (
            *({k: ""} for k in APPROVE),
            dict(primary_thesis="forged"),
            dict(period="forged"),
            dict(analysis_level="L3"),
            dict(valuation_at="2025-01-01"),
            dict(formed_at=""),
            dict(review_note=" "),
            dict(bear_g="NaN"),
            dict(base_fcff_1=""),
            dict(bull_wacc="1e-1"),
            dict(debt_value_basis="estimated_economic", debt_amount=""),
            dict(debt_amount="1"),
            dict(minority_value_basis="unverified"),
            dict(other_senior_claims_sensitivity=""),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                valuation_payload(self.before, dict(fields, **change))
        p = valuation_payload(self.before, dict(fields, base_g="0.1"))
        with self.assertRaises(AppError):
            command(self.c, "valuation-run", p)

    def test_invalid_inputs_identify_the_field_in_chinese(self):
        fields = dict(
            valuation_options(self.before, self.sid, self.run_id)["fields"], security=self.sid, **APPROVE
        )
        for change, label in (
            (dict(bear_fcff_1="bad"), "悲观"),
            (dict(risk=""), "风险"),
            (dict(debt_rationale=""), "债务"),
            (dict(primary_thesis=""), "主逻辑"),
        ):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, label):
                valuation_payload(self.before, dict(fields, **change))
