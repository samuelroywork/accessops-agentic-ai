"""Offline tests for the shared single/batch orchestrator."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.decide import _run_batch


class BatchDecisionTests(unittest.TestCase):
    def test_batch_uses_shared_decide_and_retains_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "cases.jsonl"
            output = root / "out.jsonl"
            source.write_text(
                '\n'.join(
                    [
                        json.dumps({"id": "R1", "requester": "u01", "request_text": "one"}),
                        json.dumps({"id": "R2", "requester": "u02", "request_text": "two"}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            def fake_decide(system, request_id, request_text, requester, write_audit=True):
                if request_id == "R2":
                    raise RuntimeError("synthetic failure")
                return {"id": request_id, "system": system, "request_text": request_text}

            with patch("app.decide.decide", side_effect=fake_decide):
                counts = _run_batch("agent", source, output, write_audit=False)

            rows = [json.loads(line) for line in output.read_text().splitlines()]
            self.assertEqual(counts, {"total": 2, "completed": 2, "errors": 1})
            self.assertIsNone(rows[0]["error"])
            self.assertIn("synthetic failure", rows[1]["error"])


if __name__ == "__main__":
    unittest.main()
