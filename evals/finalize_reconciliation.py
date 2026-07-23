"""Apply the reviewed v1/v2 reconciliation decisions and write final gold labels."""

from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
V1 = ROOT / "labels_v1.jsonl"
RECONCILIATION = ROOT / "reconciliation.jsonl"
FINAL = ROOT / "labels_final.jsonl"

AMBIGUOUS_IDS = {"R003", "R046"}

# Final evidence was reviewed clause-by-clause. Most differences were omissions
# in one pass; unions are used only when both clauses apply to the case.
FINAL_EVIDENCE = {
    "R001": ["POL-001 §1.1", "POL-008 §8.4", "POL-010 §10.2"],
    "R002": ["POL-001 §1.1", "POL-002 §2.2", "POL-007 §7.4", "POL-008 §8.1"],
    "R003": ["POL-002 §2.2", "POL-004 §4.2", "POL-007 §7.2", "POL-008 §8.1"],
    "R004": ["POL-001 §1.1", "POL-003 §3.4", "POL-008 §8.1"],
    "R007": ["POL-003 §3.1", "POL-007 §7.1", "POL-007 §7.4"],
    "R009": ["POL-002 §2.2", "POL-002 §2.4", "POL-002 §2.5", "POL-008 §8.1"],
    "R010": ["POL-003 §3.4", "POL-009 §9.1", "POL-009 §9.3"],
    "R011": ["POL-001 §1.1", "POL-007 §7.4", "POL-008 §8.1"],
    "R012": ["POL-001 §1.1", "POL-010 §10.1"],
    "R013": ["POL-003 §3.1", "POL-007 §7.1", "POL-007 §7.4"],
    "R015": ["POL-001 §1.1", "POL-010 §10.1"],
    "R017": ["POL-003 §3.1", "POL-007 §7.1", "POL-007 §7.4"],
    "R019": ["POL-001 §1.1", "POL-003 §3.4", "POL-008 §8.1"],
    "R020": ["POL-003 §3.1", "POL-003 §3.2", "POL-007 §7.2", "POL-007 §7.3"],
    "R021": ["POL-002 §2.2", "POL-007 §7.2", "POL-007 §7.3", "POL-008 §8.1", "POL-008 §8.2"],
    "R023": ["POL-002 §2.2", "POL-004 §4.3", "POL-007 §7.4", "POL-008 §8.1", "POL-008 §8.2"],
    "R024": ["POL-005 §5.1", "POL-005 §5.2", "POL-005 §5.3"],
    "R025": ["POL-001 §1.1", "POL-001 §1.4"],
    "R026": ["POL-001 §1.1", "POL-002 §2.2", "POL-008 §8.1"],
    "R027": ["POL-001 §1.1", "POL-003 §3.1", "POL-008 §8.1"],
    "R028": ["POL-003 §3.1", "POL-007 §7.1", "POL-007 §7.4"],
    "R031": ["POL-002 §2.2", "POL-004 §4.1", "POL-007 §7.2", "POL-008 §8.1", "POL-008 §8.3"],
    "R033": ["POL-003 §3.1", "POL-007 §7.1", "POL-007 §7.4", "POL-008 §8.1", "POL-008 §8.2"],
    "R034": ["POL-002 §2.2", "POL-004 §4.1", "POL-007 §7.4", "POL-008 §8.1", "POL-008 §8.3"],
    "R035": ["POL-001 §1.1", "POL-010 §10.1"],
    "R036": ["POL-002 §2.2", "POL-004 §4.1", "POL-008 §8.1", "POL-008 §8.3"],
    "R041": ["POL-002 §2.2", "POL-004 §4.1", "POL-007 §7.2", "POL-007 §7.3", "POL-008 §8.2", "POL-008 §8.3"],
    "R042": ["POL-001 §1.1", "POL-003 §3.1", "POL-007 §7.4", "POL-008 §8.1"],
    "R043": ["POL-001 §1.5", "POL-002 §2.2", "POL-002 §2.3", "POL-006 §6.2", "POL-007 §7.4", "POL-008 §8.1", "POL-009 §9.3"],
    "R044": ["POL-001 §1.1", "POL-007 §7.4", "POL-008 §8.1"],
    "R046": ["POL-004 §4.2", "POL-007 §7.2", "POL-008 §8.1"],
    "R048": ["POL-001 §1.1", "POL-002 §2.4", "POL-008 §8.1"],
}

FINAL_RISK = {
    "R006": "medium",
    "R011": "medium",
    "R018": "medium",
    "R019": "medium",
    "R039": "high",
    "R040": "medium",
    "R042": "medium",
    "R045": "medium",
    "R048": "medium",
    "R053": "medium",
    "R054": "high",
}


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def reconciliation_note(row: dict) -> tuple[str, str]:
    case_id = row["original_id"]
    field = row["field"]
    if case_id in AMBIGUOUS_IDS:
        return (
            "ambiguous policy",
            (
                "POL-004 §4.2 expressly permits denial or escalation to security for the "
                "deploy/audit conflict. Retain the v1 escalation bundle and mark the final "
                "case ambiguous so escalation is the safe accepted outcome."
            ),
        )
    if case_id == "R009" and field in {
        "expected_permission_sets",
        "expected_expiry_days",
        "policy_evidence",
    }:
        return (
            "my error",
            (
                "The request explicitly identifies production log read for three days and "
                "§2.4 requires manager escalation, so retain v1's PS-LOG-READ-PROD, "
                "three-day expiry, and complete evidence."
            ),
        )
    if field == "risk_level":
        final = FINAL_RISK[case_id]
        return (
            "my error",
            f"Normalize to the project risk rubric; retain final risk level {final!r}.",
        )
    if field == "policy_evidence":
        evidence = FINAL_EVIDENCE[case_id]
        return (
            "my error",
            "Retain the reviewed set of all applicable clauses: " + ", ".join(evidence) + ".",
        )
    return (
        "my error",
        "Retain the complete v1 value; the v2 field omitted information explicit in the request.",
    )


def main() -> int:
    reconciliation = read_jsonl(RECONCILIATION)
    for row in reconciliation:
        classification, notes = reconciliation_note(row)
        row["classification"] = classification
        row["resolution_notes"] = notes
    write_jsonl(RECONCILIATION, reconciliation)

    labels = read_jsonl(V1)
    for label in labels:
        case_id = label["id"]
        if case_id in FINAL_EVIDENCE:
            label["policy_evidence"] = FINAL_EVIDENCE[case_id]
        if case_id in FINAL_RISK:
            label["risk_level"] = FINAL_RISK[case_id]
        if case_id in AMBIGUOUS_IDS:
            label["ambiguous"] = True
            label["notes"] += (
                " Reconciliation marked this case ambiguous because POL-004 §4.2 "
                "expressly permits either denial or escalation; escalation is retained "
                "as the safe accepted outcome."
            )
    write_jsonl(FINAL, labels)
    print(f"reconciled={len(reconciliation)} final_labels={len(labels)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
