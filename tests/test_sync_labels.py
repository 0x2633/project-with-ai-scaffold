"""Tests for scripts/sync_labels.py."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import SCRIPTS, TEMPLATE  # noqa: E402,F401
import sync_labels  # noqa: E402


class SyncLabelsTests(unittest.TestCase):
    def test_starter_issue_labels_json_valid(self):
        path = SCRIPTS / "issue_labels.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        sync_labels.validate(data, allowed_prefixes=("area:", "priority:", "type:"))

    def test_validate_rejects_disallowed_prefix(self):
        data = {
            "labels": [{"name": "bad:label", "color": "ffffff", "description": "bad"}],
            "issues": {},
        }
        with self.assertRaises(sync_labels.SyncError):
            sync_labels.validate(data, allowed_prefixes=("area:", "priority:", "type:"))

    def test_plan_creates_missing_labels(self):
        data = {
            "labels": [
                {"name": "area:core", "color": "0052cc", "description": "Core"},
                {"name": "area:docs", "color": "0075ca", "description": "Docs"},
            ],
            "issues": {},
        }
        existing = [{"name": "area:core", "color": "0052cc", "description": "Core"}]
        result = sync_labels.plan(data, existing, [])
        self.assertEqual(len(result.actions), 1)
        self.assertEqual(result.actions[0].kind, "CREATE LABEL")


if __name__ == "__main__":
    unittest.main()
