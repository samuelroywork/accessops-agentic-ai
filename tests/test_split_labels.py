"""Offline tests for deterministic stratified label splitting."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from evals.split_labels import freeze_split, stratified_split


class SplitTests(unittest.TestCase):
    def rows(self):
        decisions = ["approve", "approve", "deny", "deny", "escalate", "escalate", "needs_info", "needs_info"]
        return [
            {"id": f"R{index:03d}", "expected_decision": decision}
            for index, decision in enumerate(decisions, 1)
        ]

    def test_stratified_split_is_deterministic_and_disjoint(self):
        dev1, test1 = stratified_split(self.rows(), 4, 42)
        dev2, test2 = stratified_split(self.rows(), 4, 42)
        self.assertEqual(dev1, dev2)
        self.assertEqual(test1, test2)
        self.assertEqual({row["id"] for row in dev1} & {row["id"] for row in test1}, set())
        self.assertEqual({row["expected_decision"] for row in test1}, {"approve", "deny", "escalate", "needs_info"})

    def test_freeze_writes_hash_manifest_and_refuses_accidental_overwrite(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            labels = root / "labels.jsonl"
            labels.write_text("".join(json.dumps(row) + "\n" for row in self.rows()))
            dev, test, manifest = root / "dev.jsonl", root / "test.jsonl", root / "manifest.json"
            result = freeze_split(labels, dev, test, manifest, test_size=4, seed=42)
            self.assertEqual(result["test"]["count"], 4)
            self.assertTrue(result["test"]["sha256"])
            with self.assertRaises(FileExistsError):
                freeze_split(labels, dev, test, manifest, test_size=4, seed=42)


if __name__ == "__main__":
    unittest.main()
