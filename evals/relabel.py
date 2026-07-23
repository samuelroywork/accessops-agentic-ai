"""Mechanics for a human blind second labeling pass and reconciliation."""

import argparse
import hashlib
import json
import random
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence, Tuple


ROOT = Path(__file__).resolve().parent.parent
REQUESTS = ROOT / "evals" / "requests.jsonl"
BLIND_REQUESTS = ROOT / "evals" / "requests_blind_v2.jsonl"
MAPPING = ROOT / "evals" / ".blind_id_map.json"
DISAGREEMENTS = ROOT / "evals" / "reconciliation.jsonl"
SUMMARY = ROOT / "evals" / "self_agreement.json"
FIELDS = (
    "expected_decision",
    "expected_resource",
    "expected_environment",
    "expected_permission_sets",
    "expected_approver",
    "expected_expiry_days",
    "risk_level",
    "missing_info",
    "policy_evidence",
)
CLASSIFICATIONS = {"my error", "ambiguous policy", "bad case"}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    rows = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{line_number}: invalid JSON ({exc})") from exc
        if not isinstance(row, dict):
            raise ValueError(f"{path}:{line_number}: expected a JSON object")
        rows.append(row)
    return rows


def _index(rows: Iterable[Dict[str, Any]], kind: str) -> Dict[str, Dict[str, Any]]:
    indexed = {}
    for row in rows:
        row_id = row.get("id")
        if not isinstance(row_id, str) or not row_id:
            raise ValueError(f"{kind}: missing non-empty string id")
        if row_id in indexed:
            raise ValueError(f"{kind}: duplicate id {row_id}")
        indexed[row_id] = row
    return indexed


def _write_jsonl(path: Path, rows: Sequence[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def prepare_blind_pass(
    requests_path: Path,
    output_path: Path,
    mapping_path: Path,
    *,
    seed: int,
    force: bool = False,
) -> Dict[str, Any]:
    """Shuffle requests and replace IDs without adding or inferring labels."""
    existing = [str(path) for path in (output_path, mapping_path) if path.exists()]
    if existing and not force:
        raise FileExistsError(f"Refusing to overwrite blind-pass files: {existing}")
    rows = _read_jsonl(requests_path)
    _index(rows, "requests")
    shuffled = [dict(row) for row in rows]
    random.Random(seed).shuffle(shuffled)

    blind_rows = []
    mapping = {}
    for position, row in enumerate(shuffled, 1):
        original_id = row["id"]
        blind_id = f"B{position:03d}"
        mapping[blind_id] = original_id
        blind_rows.append(
            {
                "id": blind_id,
                "request_text": row["request_text"],
                "requester": row["requester"],
            }
        )

    prepared_at = _utc_now()
    payload = {
        "prepared_at": prepared_at.isoformat(),
        "seed": seed,
        "source": str(requests_path),
        "source_sha256": _sha256(requests_path),
        "count": len(blind_rows),
        "blind_to_original": mapping,
        "instruction": "Do not inspect this mapping until labels_v2.jsonl is complete.",
    }
    _write_jsonl(output_path, blind_rows)
    mapping_path.parent.mkdir(parents=True, exist_ok=True)
    mapping_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return {
        "blind_requests": str(output_path),
        "mapping": str(mapping_path),
        "count": len(blind_rows),
        "prepared_at": prepared_at.isoformat(),
    }


def _normalized(field: str, value: Any) -> Any:
    if field in {"expected_permission_sets", "policy_evidence", "missing_info"}:
        return sorted(value or [])
    if field == "expected_approver" and isinstance(value, str) and "_and_" in value:
        return sorted(value.split("_and_"))
    return value


def compare_passes(
    v1_path: Path,
    v2_path: Path,
    mapping_path: Path,
    disagreements_path: Path,
    summary_path: Path,
) -> Dict[str, Any]:
    """Compare independent labels without choosing which label is correct."""
    v1 = _index(_read_jsonl(v1_path), "v1 labels")
    v2 = _index(_read_jsonl(v2_path), "v2 labels")
    mapping_payload = json.loads(mapping_path.read_text(encoding="utf-8"))
    mapping = mapping_payload.get("blind_to_original")
    if not isinstance(mapping, dict):
        raise ValueError(f"{mapping_path}: blind_to_original mapping is missing")
    if set(v2) != set(mapping):
        raise ValueError("v2 IDs do not exactly match the blind ID mapping")
    if set(v1) != set(mapping.values()):
        raise ValueError("v1 IDs do not exactly match the original IDs in the mapping")

    totals = {field: 0 for field in FIELDS}
    agreements = {field: 0 for field in FIELDS}
    disagreements = []
    for blind_id, original_id in mapping.items():
        left = v1[original_id]
        right = v2[blind_id]
        if left.get("request_text") != right.get("request_text"):
            raise ValueError(f"{blind_id}: request text differs between passes")
        for field in FIELDS:
            totals[field] += 1
            left_value = _normalized(field, left.get(field))
            right_value = _normalized(field, right.get(field))
            if left_value == right_value:
                agreements[field] += 1
                continue
            disagreements.append(
                {
                    "original_id": original_id,
                    "blind_id": blind_id,
                    "field": field,
                    "v1": left.get(field),
                    "v2": right.get(field),
                    "classification": None,
                    "resolution_notes": "",
                }
            )

    prepared_at = datetime.fromisoformat(mapping_payload["prepared_at"])
    compared_at = _utc_now()
    gap_hours = (compared_at - prepared_at).total_seconds() / 3600
    summary = {
        "compared_at": compared_at.isoformat(),
        "blind_gap_hours": round(gap_hours, 2),
        "case_count": len(v1),
        "field_agreement": {
            field: {
                "agreed": agreements[field],
                "total": totals[field],
                "rate": agreements[field] / totals[field] if totals[field] else None,
            }
            for field in FIELDS
        },
        "decision_agreement_statement": (
            f"{agreements['expected_decision']}/{totals['expected_decision']}"
        ),
        "disagreement_count": len(disagreements),
        "disagreements": str(disagreements_path),
    }
    _write_jsonl(disagreements_path, disagreements)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def validate_reconciliation(path: Path) -> Dict[str, Any]:
    rows = _read_jsonl(path)
    counts = {classification: 0 for classification in sorted(CLASSIFICATIONS)}
    for row in rows:
        classification = row.get("classification")
        if classification not in CLASSIFICATIONS:
            raise ValueError(
                f"{row.get('original_id')}/{row.get('field')}: classification must be "
                f"one of {sorted(CLASSIFICATIONS)}"
            )
        if not str(row.get("resolution_notes") or "").strip():
            raise ValueError(
                f"{row.get('original_id')}/{row.get('field')}: resolution_notes is required"
            )
        counts[classification] += 1
    return {"reconciled": len(rows), "classification_counts": counts}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Blind relabel and reconciliation mechanics")
    sub = parser.add_subparsers(dest="command", required=True)

    shuffle = sub.add_parser("shuffle")
    shuffle.add_argument("--requests", type=Path, default=REQUESTS)
    shuffle.add_argument("--out", type=Path, default=BLIND_REQUESTS)
    shuffle.add_argument("--mapping", type=Path, default=MAPPING)
    shuffle.add_argument("--seed", type=int, default=20260721)
    shuffle.add_argument("--force", action="store_true")

    compare = sub.add_parser("compare")
    compare.add_argument("--v1", required=True, type=Path)
    compare.add_argument("--v2", required=True, type=Path)
    compare.add_argument("--mapping", type=Path, default=MAPPING)
    compare.add_argument("--out", type=Path, default=DISAGREEMENTS)
    compare.add_argument("--summary", type=Path, default=SUMMARY)

    reconcile = sub.add_parser("validate-reconciliation")
    reconcile.add_argument("--file", type=Path, default=DISAGREEMENTS)
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        if args.command == "shuffle":
            result = prepare_blind_pass(
                args.requests,
                args.out,
                args.mapping,
                seed=args.seed,
                force=args.force,
            )
        elif args.command == "compare":
            result = compare_passes(args.v1, args.v2, args.mapping, args.out, args.summary)
        else:
            result = validate_reconciliation(args.file)
        print(json.dumps(result, indent=2))
        return 0
    except (FileNotFoundError, FileExistsError, ValueError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
