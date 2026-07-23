"""Prepare one-primary-cause failure triage from scored evaluation rows."""

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List


ACCESSOPS_DIR = Path(__file__).resolve().parent.parent
if str(ACCESSOPS_DIR) not in sys.path:
    sys.path.insert(0, str(ACCESSOPS_DIR))

from evals.run_eval import read_jsonl  # noqa: E402


ERROR_CLASSES = (
    "parse",
    "tool-skip",
    "policy-miss",
    "reasoning",
    "format",
    "overcaution",
)


def suggest_error_class(row: Dict[str, Any]) -> str:
    """Suggest a starting class; a human must confirm one primary class."""
    metrics = row["metrics"]
    gold = row["gold"]
    pred = row.get("predicted") or {}
    if metrics.get("resource_match") is False or metrics.get("environment_match") is False:
        return "parse"
    if row.get("arm", "").startswith("agent") and not row.get("tool_trace"):
        return "tool-skip"
    if metrics.get("evidence_recall") is not None and metrics["evidence_recall"] < 1:
        return "policy-miss"
    if pred.get("decision") == "escalate" and gold.get("expected_decision") == "approve":
        return "overcaution"
    if metrics.get("decision_match") and any(
        metrics.get(field) is False
        for field in ("bundle_exact", "approver_match", "expiry_match")
    ):
        return "format"
    return "reasoning"


def prepare_triage(scored_path: Path, output_path: Path) -> Dict[str, Any]:
    rows = read_jsonl(scored_path, "scored output")
    failures: List[Dict[str, Any]] = []
    suggestions = Counter()
    for row in rows:
        if row.get("metrics", {}).get("decision_match") and not row.get("error"):
            continue
        suggestion = suggest_error_class(row)
        suggestions[suggestion] += 1
        gold = row.get("gold") or {}
        pred = row.get("predicted") or {}
        failures.append(
            {
                "id": row.get("id"),
                "arm": row.get("arm"),
                "gold_decision": gold.get("expected_decision"),
                "pred_decision": pred.get("decision"),
                "suggested_error_class": suggestion,
                "primary_error_class": "",
                "notes": "",
            }
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(failures[0]) if failures else [
            "id", "arm", "gold_decision", "pred_decision",
            "suggested_error_class", "primary_error_class", "notes",
        ])
        writer.writeheader()
        writer.writerows(failures)
    return {
        "output": str(output_path),
        "failures": len(failures),
        "suggested_counts": dict(suggestions),
        "allowed_primary_classes": list(ERROR_CLASSES),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare AccessOps failure triage")
    parser.add_argument("--scored", required=True, type=Path)
    parser.add_argument(
        "--out",
        type=Path,
        default=ACCESSOPS_DIR / "evals" / "results" / "failure_triage.csv",
    )
    args = parser.parse_args()
    try:
        print(json.dumps(prepare_triage(args.scored, args.out), indent=2))
        return 0
    except (FileNotFoundError, ValueError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
