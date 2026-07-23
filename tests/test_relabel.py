"""Offline tests for blind relabel mechanics."""

import json
import tempfile
import unittest
from pathlib import Path

from evals.relabel import compare_passes, prepare_blind_pass, validate_reconciliation


def write_jsonl(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


class RelabelWorkflowTests(unittest.TestCase):
    def test_blind_ids_compare_without_generating_labels(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            requests = root / "requests.jsonl"
            blind = root / "blind.jsonl"
            mapping = root / "map.json"
            v1 = root / "v1.jsonl"
            v2 = root / "v2.jsonl"
            disagreements = root / "reconciliation.jsonl"
            summary = root / "summary.json"
            request_rows = [
                {"id": "R1", "request_text": "one", "requester": "u01"},
                {"id": "R2", "request_text": "two", "requester": "u02"},
            ]
            write_jsonl(requests, request_rows)
            prepared = prepare_blind_pass(requests, blind, mapping, seed=7)
            self.assertEqual(prepared["count"], 2)
            blind_rows = [json.loads(line) for line in blind.read_text().splitlines()]
            self.assertEqual(set(blind_rows[0]), {"id", "request_text", "requester"})

            map_data = json.loads(mapping.read_text())["blind_to_original"]
            by_original = {row["id"]: row for row in request_rows}
            common = {
                "expected_resource": "r-pay-logs",
                "expected_environment": "dev",
                "expected_permission_sets": ["PS-LOG-READ"],
                "expected_approver": "auto",
                "expected_expiry_days": 3,
                "risk_level": "low",
                "missing_info": [],
                "policy_evidence": ["POL-001 §1.1"],
            }
            v1_rows = []
            v2_rows = []
            for blind_id, original_id in map_data.items():
                request = by_original[original_id]
                v1_rows.append({**request, **common, "expected_decision": "approve"})
                v2_rows.append(
                    {
                        **request,
                        "id": blind_id,
                        **common,
                        "expected_decision": "deny" if original_id == "R2" else "approve",
                    }
                )
            write_jsonl(v1, v1_rows)
            write_jsonl(v2, v2_rows)
            result = compare_passes(v1, v2, mapping, disagreements, summary)
            self.assertEqual(result["decision_agreement_statement"], "1/2")
            rows = [json.loads(line) for line in disagreements.read_text().splitlines()]
            self.assertEqual(len(rows), 1)
            self.assertIsNone(rows[0]["classification"])

            rows[0]["classification"] = "my error"
            rows[0]["resolution_notes"] = "v2 overlooked the auto path"
            write_jsonl(disagreements, rows)
            validated = validate_reconciliation(disagreements)
            self.assertEqual(validated["reconciled"], 1)


if __name__ == "__main__":
    unittest.main()
