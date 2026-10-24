from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from investment_ledger.macro_models import (
    indicator_definition,
    load_indicator_registry,
)


PROFILE_PATH = Path(__file__).parents[1] / "config" / "macro-indicators-v1.json"


class MacroModelTests(unittest.TestCase):
    def test_registry_contains_first_stage_indicators(self) -> None:
        registry = load_indicator_registry(PROFILE_PATH)
        expected = {
            "CN_CPI_HEADLINE",
            "CN_PPI",
            "CN_SOCIAL_FINANCING",
            "US_FED_FUNDS",
            "US_10Y",
            "US_10Y_REAL_YIELD",
            "US_2S10S",
            "US_DXY",
            "US_HY_OAS",
            "WTI_CRUDE",
            "COPPER",
            "GOLD",
        }
        self.assertTrue(expected.issubset(registry.definitions))
        definition = indicator_definition(registry, "US_10Y")
        self.assertEqual("market", definition.category)
        self.assertEqual("percent", definition.unit)
        self.assertEqual("D", definition.frequency)
        self.assertTrue(definition.source)
        self.assertTrue(definition.revision_policy)
        self.assertEqual(64, len(registry.content_sha256))

    def test_registry_hash_and_serialization_are_deterministic(self) -> None:
        first = load_indicator_registry(PROFILE_PATH)
        second = load_indicator_registry(PROFILE_PATH)
        self.assertEqual(first.content_sha256, second.content_sha256)
        payload = first.to_dict()
        self.assertEqual(first.content_sha256, payload["content_sha256"])
        self.assertEqual(
            json.dumps(payload, ensure_ascii=False, sort_keys=True),
            json.dumps(second.to_dict(), ensure_ascii=False, sort_keys=True),
        )

    def test_duplicate_series_id_is_rejected(self) -> None:
        payload = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
        duplicate = dict(payload["definitions"][0])
        payload["definitions"].append(duplicate)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "duplicate.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate series_id"):
                load_indicator_registry(path)

    def test_invalid_definition_is_rejected(self) -> None:
        payload = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
        payload["definitions"][0]["unit"] = "not-a-supported-unit"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unsupported unit"):
                load_indicator_registry(path)

    def test_unknown_series_is_rejected(self) -> None:
        registry = load_indicator_registry(PROFILE_PATH)
        with self.assertRaisesRegex(KeyError, "unknown series_id"):
            indicator_definition(registry, "NOT_A_SERIES")


if __name__ == "__main__":
    unittest.main()
