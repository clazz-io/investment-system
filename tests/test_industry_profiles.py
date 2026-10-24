from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from investment_ledger.industry_profiles import (
    evaluate_evidence_status,
    load_industry_profiles,
    required_industry_evidence,
    resolve_industry_profile,
)


PROFILE_PATH = Path(__file__).parents[1] / "config" / "industry-profiles-v1.json"


class IndustryProfileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = load_industry_profiles(PROFILE_PATH)

    def test_builtin_profiles_have_required_schema_and_unique_aliases(self) -> None:
        self.assertEqual(6, len(self.registry.profiles))
        self.assertEqual(
            {
                "technology_growth",
                "cyclical_resources",
                "power_equipment",
                "pharma_healthcare",
                "consumer_stable",
                "bank_financial",
            },
            set(self.registry.profiles),
        )
        aliases = []
        for profile in self.registry.profiles.values():
            self.assertTrue(profile.profile_version)
            self.assertTrue(profile.stock_types)
            self.assertTrue(profile.valuation_models)
            self.assertIn("drivers", profile.outlook)
            self.assertIn("leading_indicators", profile.outlook)
            self.assertIn("cycle_required", profile.outlook)
            self.assertIn("competition_checks", profile.outlook)
            self.assertTrue(profile.company_evidence)
            self.assertTrue(profile.risk_checks)
            self.assertTrue(profile.freshness_days)
            self.assertIn("stale_required", profile.degradation)
            self.assertIn("missing_risk", profile.degradation)
            aliases.extend(profile.aliases)
        self.assertEqual(len(aliases), len({item.casefold() for item in aliases}))
        self.assertEqual(64, len(self.registry.content_sha256))

    def test_resolves_industry_aliases_and_compatibility(self) -> None:
        self.assertEqual("technology_growth", self.registry.resolve(" AI ").profile_id)
        self.assertEqual("cyclical_resources", self.registry.resolve("煤炭").profile_id)
        self.assertEqual("power_equipment", self.registry.resolve("电网设备").profile_id)
        self.assertEqual("pharma_healthcare", self.registry.resolve("创新药").profile_id)
        self.assertEqual("consumer_stable", self.registry.resolve("白酒").profile_id)
        self.assertEqual("bank_financial", self.registry.resolve("银行").profile_id)

        resolved = resolve_industry_profile(self.registry, "AI", "growth")
        self.assertEqual("resolved", resolved.status)
        self.assertEqual(
            ("technology_growth", "theme"), resolved.valuation_candidates
        )

    def test_unknown_industry_does_not_fall_back(self) -> None:
        resolved = resolve_industry_profile(self.registry, "未知行业", "growth")
        self.assertEqual("unknown_industry", resolved.status)
        self.assertEqual((), resolved.valuation_candidates)
        self.assertIn("unknown_industry", resolved.reason_codes)

    def test_incompatible_stock_type_does_not_receive_valuation_candidates(self) -> None:
        resolved = resolve_industry_profile(self.registry, "银行", "growth")
        self.assertEqual("incompatible_stock_type", resolved.status)
        self.assertEqual((), resolved.valuation_candidates)
        self.assertIn("incompatible_stock_type", resolved.reason_codes)

    def test_requirements_include_template_snapshot_and_flattened_evidence(self) -> None:
        resolved = resolve_industry_profile(self.registry, "AI", "growth")
        requirements = required_industry_evidence(resolved)
        self.assertEqual("technology_growth", requirements["profile_id"])
        self.assertEqual(resolved.template_version, requirements["template_version"])
        self.assertEqual(
            resolved.template_sha256, requirements["template_sha256"]
        )
        self.assertEqual(
            list(resolved.valuation_candidates), requirements["valuation_candidates"]
        )
        evidence_ids = [item["evidence_id"] for item in requirements["required_evidence"]]
        self.assertTrue(any(item.startswith("outlook.") for item in evidence_ids))
        self.assertTrue(any(item.startswith("company.") for item in evidence_ids))
        self.assertTrue(any(item.startswith("risk.") for item in evidence_ids))

    def test_missing_evidence_is_blocked(self) -> None:
        resolved = resolve_industry_profile(self.registry, "煤炭", "cycle")
        status = evaluate_evidence_status(resolved, {}, as_of="2026-10-24")
        self.assertEqual("blocked", status.status)
        self.assertIn("missing_required_evidence", status.reason_codes)
        self.assertTrue(status.missing_keys)
        self.assertTrue(any(item.startswith("risk.") for item in status.missing_keys))

    def test_unverified_evidence_is_not_ready(self) -> None:
        resolved = resolve_industry_profile(self.registry, "白酒", "value")
        requirements = required_industry_evidence(resolved)
        supplied = {
            item["evidence_id"]: {
                "status": "verified",
                "as_of": "2026-10-20",
            }
            for item in requirements["required_evidence"]
        }
        first_key = requirements["required_evidence"][0]["evidence_id"]
        supplied[first_key]["status"] = "unverified"
        status = evaluate_evidence_status(resolved, supplied, as_of="2026-10-24")
        self.assertEqual("unverified", status.status)
        self.assertIn("unverified_evidence", status.reason_codes)
        self.assertIn(first_key, status.unverified_keys)

    def test_stale_evidence_is_blocked(self) -> None:
        resolved = resolve_industry_profile(self.registry, "AI", "growth")
        requirements = required_industry_evidence(resolved)
        supplied = {
            item["evidence_id"]: {
                "status": "verified",
                "as_of": "2026-10-20",
            }
            for item in requirements["required_evidence"]
        }
        target = next(
            item for item in requirements["required_evidence"]
            if item["category"] == "company_financials"
        )
        supplied[target["evidence_id"]]["as_of"] = "2025-01-01"
        status = evaluate_evidence_status(resolved, supplied, as_of="2026-10-24")
        self.assertEqual("blocked", status.status)
        self.assertIn("stale_evidence", status.reason_codes)
        self.assertIn(target["evidence_id"], status.stale_keys)

    def test_verified_evidence_is_ready(self) -> None:
        resolved = resolve_industry_profile(self.registry, "银行", "value")
        requirements = required_industry_evidence(resolved)
        supplied = {
            item["evidence_id"]: {
                "status": "verified",
                "as_of": "2026-10-24",
            }
            for item in requirements["required_evidence"]
        }
        status = evaluate_evidence_status(resolved, supplied, as_of="2026-10-24")
        self.assertEqual("ready", status.status)
        self.assertEqual((), status.reason_codes)
        self.assertEqual((), status.missing_keys)
        self.assertEqual((), status.unverified_keys)
        self.assertEqual((), status.stale_keys)

    def test_duplicate_alias_is_rejected(self) -> None:
        payload = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
        payload["profiles"][1]["aliases"].append(payload["profiles"][0]["aliases"][0])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "profiles.json"
            path.write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            with self.assertRaisesRegex(ValueError, "duplicate alias"):
                load_industry_profiles(path)


if __name__ == "__main__":
    unittest.main()
