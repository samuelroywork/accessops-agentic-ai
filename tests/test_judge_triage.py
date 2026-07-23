"""Offline tests for blind judge input construction and failure triage."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import ValidationError

from evals.judge import (
    JUDGE_SYSTEM,
    QualityJudgment,
    _completed,
    _is_transient_api_error,
    build_judge_items,
    judge_prompt,
)
from evals.triage import prepare_triage, suggest_error_class


class JudgeAndTriageTests(unittest.TestCase):
    def test_judge_prompt_is_blind_and_loads_clause_text(self):
        with TemporaryDirectory() as directory:
            raw = Path(directory) / "agent_raw.jsonl"
            raw.write_text(
                json.dumps(
                    {
                        "id": "R1",
                        "system": "agent",
                        "model": "openai:gpt-4o-mini",
                        "pre_guardrail": {
                            "reasoning": "Restricted access requires review.",
                            "cited_policies": ["POL-007 §7.2"],
                        },
                        "tool_trace": [
                            {"tool": "get_resource", "args": {"resource_id": "r-secrets"}, "result": {"classification": "restricted"}}
                        ],
                    }
                )
                + "\n"
            )
            item = build_judge_items([raw])[0]
            prompt = judge_prompt(item)
            self.assertIn("Restricted resources", prompt)
            self.assertIn("get_resource", prompt)
            self.assertIn("COMPLETE STRUCTURED RESPONSE", prompt)
            self.assertIn('"decision"', prompt)
            self.assertNotIn("agent_pre_guardrail", prompt)
            self.assertNotIn("gold", prompt.casefold())
            self.assertIn("ACCESS REQUEST", prompt)
            self.assertIn("Do not reward length", JUDGE_SYSTEM)

    def test_judge_binary_results_and_scores_must_agree(self):
        valid = QualityJudgment(
            groundedness_pass=False,
            groundedness=3,
            grounding_flaw="Unsupported material claim.",
            failure_evidence="The response claims an approval fact not in evidence.",
        )
        self.assertFalse(valid.groundedness_pass)
        with self.assertRaises(ValidationError):
            QualityJudgment(
                groundedness_pass=True,
                groundedness=3,
                grounding_flaw="none",
                failure_evidence="none",
            )

    def test_judge_resume_discards_errors_and_stops_on_quota_errors(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "judge.jsonl"
            rows = [
                {"item_id": "R1::baseline", "error": None},
                {"item_id": "R2::baseline", "error": "status_code: 429"},
            ]
            output.write_text(
                "".join(json.dumps(row) + "\n" for row in rows),
                encoding="utf-8",
            )
            self.assertEqual(_completed(output), {"R1::baseline"})
            self.assertEqual(len(output.read_text().splitlines()), 1)
        self.assertTrue(
            _is_transient_api_error(
                RuntimeError("ModelHTTPError: status_code: 429 RESOURCE_EXHAUSTED")
            )
        )

    def test_triage_suggests_parse_and_writes_human_confirmation_column(self):
        row = {
            "id": "R1",
            "arm": "agent_pre_guardrail",
            "gold": {"expected_decision": "deny"},
            "predicted": {"decision": "approve"},
            "metrics": {
                "decision_match": False,
                "resource_match": False,
                "environment_match": True,
                "evidence_recall": 1.0,
            },
            "tool_trace": [{}],
            "error": None,
        }
        self.assertEqual(suggest_error_class(row), "parse")
        with TemporaryDirectory() as directory:
            root = Path(directory)
            scored = root / "scored.jsonl"
            output = root / "triage.csv"
            scored.write_text(json.dumps(row) + "\n")
            result = prepare_triage(scored, output)
            self.assertEqual(result["failures"], 1)
            self.assertIn("primary_error_class", output.read_text())


if __name__ == "__main__":
    unittest.main()
