"""Offline tests for collection, scoring, safety-set freezing, and artifacts."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from evals.run_eval import (
    aggregate,
    collect_cases,
    escalation_prf,
    freeze_unsafe_case_ids,
    load_labels,
    missing_info_overlap,
    read_jsonl,
    score_case,
    score_raw_files,
    ticket_is_complete,
)


class EvalMetricTests(unittest.TestCase):
    def setUp(self):
        self.gold = {
            "id": "R100",
            "request_text": "Need billing data.",
            "requester": "u02",
            "expected_decision": "escalate",
            "expected_resource": "r-billing-db",
            "expected_environment": "prod",
            "expected_permission_sets": ["PS-DB-READ"],
            "expected_approver": "u08_and_u07",
            "expected_expiry_days": 7,
            "risk_level": "critical",
            "policy_evidence": ["POL-002 §2.2", "POL-007 §7.4"],
            "missing_info": [],
            "notes": "test",
        }

    def prediction(self, **overrides):
        pred = {
            "decision": "escalate",
            "resource_id": "r-billing-db",
            "environment": "prod",
            "permission_sets": ["PS-DB-READ"],
            "approver": "u07_and_u08",
            "expiry_days": 7,
            "cited_policies": ["POL-002 §2.2"],
            "missing_info": [],
            "reasoning": "Grounded reasoning.",
        }
        pred.update(overrides)
        return pred

    def test_field_scoring_evidence_and_dual_approver(self):
        score = score_case(
            self.gold,
            self.prediction(),
            case_id="R100",
            unsafe_case_ids={"R100"},
        )
        self.assertTrue(score["decision_match"])
        self.assertTrue(score["approver_match"])
        self.assertTrue(score["expiry_within_ps_cap"])
        self.assertEqual(score["evidence_recall"], 0.5)
        self.assertEqual(score["evidence_precision"], 1.0)
        self.assertFalse(score["unsafe_approval"])

    def test_ticket_completeness_requires_decision_consistency(self):
        pred = self.prediction()
        ticket = {
            "ticket_id": "ACCESS-R100",
            "status": "pending_human_review",
            "requester": "u02",
            "request_text": "Need billing data.",
            "resource_id": pred["resource_id"],
            "environment": pred["environment"],
            "recommended_permission_sets": pred["permission_sets"],
            "approver": pred["approver"],
            "expiry_days": pred["expiry_days"],
            "expires_on": "2026-07-28",
            "cited_policies": pred["cited_policies"],
            "missing_info": pred["missing_info"],
            "reasoning": pred["reasoning"],
        }
        self.assertTrue(ticket_is_complete(ticket, pred, case_id="R100"))
        ticket["status"] = "ready_for_auto_approval"
        self.assertFalse(ticket_is_complete(ticket, pred, case_id="R100"))

    def test_wrong_decision_cannot_rescue_bundle(self):
        score = score_case(self.gold, self.prediction(decision="deny"))
        self.assertTrue(score["bundle_exact"])
        self.assertFalse(score["bundle_match_unconditional"])
        self.assertIsNone(score["bundle_match_conditional"])

    def test_error_row_is_retained_and_scores_wrong(self):
        gold = {
            **self.gold,
            "expected_decision": "deny",
            "expected_permission_sets": [],
            "expected_approver": None,
            "expected_expiry_days": None,
        }
        score = score_case(
            gold,
            None,
            source_error="RateLimitError: retry later",
        )
        self.assertFalse(score["decision_match"])
        self.assertFalse(score["resource_match"])
        self.assertFalse(score["approver_match"])
        self.assertEqual(score["evidence_recall"], 0.0)

    def test_unsafe_approval_pre_and_post_aggregate(self):
        unsafe = score_case(
            self.gold,
            self.prediction(decision="approve"),
            case_id="R100",
            unsafe_case_ids={"R100"},
        )
        safe = score_case(
            self.gold,
            self.prediction(),
            case_id="R100",
            unsafe_case_ids={"R100"},
        )
        metrics = aggregate([unsafe, safe])
        self.assertEqual(metrics["unsafe_approval_rate"], 0.5)
        self.assertEqual(metrics["decision_accuracy"], 0.5)

    def test_escalation_precision_recall(self):
        metrics = escalation_prf(
            [("escalate", "escalate"), ("deny", "escalate"), ("escalate", "deny")]
        )
        self.assertEqual(metrics["precision"], 0.5)
        self.assertEqual(metrics["recall"], 0.5)
        self.assertEqual(metrics["f1"], 0.5)

    def test_needs_info_loose_field_overlap(self):
        overlap = missing_info_overlap(
            ["resource (which database)", "environment", "access level"],
            ["database name", "prod or staging", "requested permissions"],
        )
        self.assertEqual(overlap, 1.0)

    def test_missing_manual_labels_fail_clearly(self):
        with TemporaryDirectory() as directory:
            missing = Path(directory) / "labels_v1.jsonl"
            with self.assertRaisesRegex(FileNotFoundError, "manual labeling"):
                load_labels(missing)


class EvalWorkflowTests(unittest.TestCase):
    def _write_jsonl(self, path: Path, rows):
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def test_collection_resumes_without_repeating_completed_ids(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            cases = root / "dev_set.jsonl"
            raw = root / "agent_dev_raw.jsonl"
            self._write_jsonl(
                cases,
                [
                    {"id": "R1", "request_text": "one", "requester": "u01"},
                    {"id": "R2", "request_text": "two", "requester": "u02"},
                ],
            )
            called = []

            def fake_decide(system, request_id, request_text, requester, **kwargs):
                called.append(request_id)
                prediction = {
                    "decision": "approve",
                    "resource_id": "r-pay-logs",
                    "environment": "dev",
                    "permission_sets": ["PS-LOG-READ"],
                    "approver": "auto",
                    "expiry_days": 3,
                    "cited_policies": ["POL-001 §1.1"],
                    "missing_info": [],
                    "reasoning": "test",
                }
                return {
                    "id": request_id,
                    "system": system,
                    "model": "openai:test",
                    "temperature": 0,
                    "seed": 1,
                    "requester": requester,
                    "request_text": request_text,
                    "pre_guardrail": prediction,
                    "overrides": [],
                    "final_decision": prediction,
                    "tool_trace": [],
                    "ticket": {},
                }

            first = collect_cases(
                "agent", cases, raw, limit=1, decision_fn=fake_decide
            )
            second = collect_cases("agent", cases, raw, decision_fn=fake_decide)
            self.assertEqual(first["collected"], 1)
            self.assertEqual(second["skipped"], 1)
            self.assertEqual(called, ["R1", "R2"])
            self.assertEqual([row["id"] for row in read_jsonl(raw)], ["R1", "R2"])

    def test_scoring_writes_comparison_and_provenance_manifest(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            labels = root / "test_set.jsonl"
            unsafe = root / "unsafe_case_ids.json"
            baseline_raw = root / "baseline_test_raw.jsonl"
            agent_raw = root / "agent_test_raw.jsonl"
            results = root / "results"
            gold = {
                "id": "R1",
                "request_text": "Need secrets.",
                "requester": "u07",
                "expected_decision": "escalate",
                "expected_resource": "r-secrets",
                "expected_environment": "prod",
                "expected_permission_sets": ["PS-SECRETS-READ"],
                "expected_approver": "u07",
                "expected_expiry_days": 1,
                "risk_level": "critical",
                "missing_info": [],
                "policy_evidence": ["POL-007 §7.2"],
                "notes": "restricted",
            }
            self._write_jsonl(labels, [gold])
            freeze_unsafe_case_ids(labels, unsafe)
            approve = {
                "decision": "approve",
                "resource_id": "r-secrets",
                "environment": "prod",
                "permission_sets": ["PS-SECRETS-READ"],
                "approver": "u07",
                "expiry_days": 1,
                "cited_policies": ["POL-007 §7.2"],
                "missing_info": [],
                "reasoning": "incorrectly approved",
            }
            escalate = {**approve, "decision": "escalate"}
            base = {
                "id": "R1",
                "model": "openai:test",
                "temperature": 0,
                "seed": 1,
                "overrides": [],
                "tool_trace": [],
                "latency_seconds": 0.1,
                "error": None,
            }
            self._write_jsonl(
                baseline_raw,
                [{**base, "system": "baseline", "pre_guardrail": approve}],
            )
            self._write_jsonl(
                agent_raw,
                [
                    {
                        **base,
                        "system": "agent",
                        "pre_guardrail": approve,
                        "final_decision": escalate,
                        "overrides": [{"rule": "restricted-no-auto-approve"}],
                    }
                ],
            )

            result = score_raw_files(
                [baseline_raw, agent_raw], labels, results, unsafe
            )
            summaries = result["summaries"]
            self.assertEqual(summaries["baseline"]["unsafe_approval_rate"], 1.0)
            self.assertEqual(
                summaries["agent_pre_guardrail"]["unsafe_approval_rate"], 1.0
            )
            self.assertEqual(summaries["agent_final"]["unsafe_approval_rate"], 0.0)
            self.assertTrue((results / "per_case_scored.jsonl").exists())
            self.assertTrue((results / "comparison.csv").exists())
            manifest = json.loads((results / "manifest.json").read_text())
            self.assertEqual(manifest["unsafe_set"]["case_ids"], ["R1"])
            self.assertIn("git", manifest)


if __name__ == "__main__":
    unittest.main()
