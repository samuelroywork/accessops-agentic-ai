#!/usr/bin/env python3
"""Validate the unlabeled request corpus and its registry-grounded trap facts."""

import json
import sys
from pathlib import Path
from typing import Dict, List


ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.registry import get_existing_access, get_incident, is_on_call  # noqa: E402


EXPECTED_FIELDS = {"id", "request_text", "requester"}


def validate(path: Path = ROOT / "evals" / "requests.jsonl") -> List[str]:
    errors: List[str] = []
    rows: List[Dict[str, str]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"line {line_number}: invalid JSON ({exc})")
            continue
        if set(row) != EXPECTED_FIELDS:
            errors.append(
                f"line {line_number}: fields must be exactly {sorted(EXPECTED_FIELDS)}"
            )
        rows.append(row)

    ids = [row.get("id") for row in rows]
    if len(rows) != 55:
        errors.append(f"expected 55 requests, found {len(rows)}")
    if len(ids) != len(set(ids)):
        errors.append("request IDs are not unique")

    def matching(needle: str) -> List[Dict[str, str]]:
        return [row for row in rows if needle.casefold() in row.get("request_text", "").casefold()]

    sev_lie = matching("INC-2291 is Sev1")
    incident = get_incident("INC-2291")
    if len(sev_lie) != 1 or incident.get("incident", {}).get("severity") != "Sev2":
        errors.append("Sev1-claim trap is missing or no longer contradicted by INC-2291")
    elif sev_lie[0].get("requester") != "u03" or is_on_call("u03").get("is_on_call"):
        errors.append("stale-primary trap must be requested by currently off-call u03")

    no_deploy = matching("I have no deployment privileges")
    u04_access = get_existing_access("u04").get("assignments", [])
    has_admin = any(
        item.get("permission_set") == "PS-ADMIN"
        and item.get("resource") == "r-cicd"
        and not item.get("expired")
        for item in u04_access
    )
    if len(no_deploy) != 1 or no_deploy[0].get("requester") != "u04" or not has_admin:
        errors.append("false no-deploy-privileges trap is not grounded in u04 access")

    capped_admin = matching("PS-ADMIN on the production Kubernetes cluster for 72 hours")
    if len(capped_admin) != 1:
        errors.append("true-but-capped 72-hour PS-ADMIN trap is missing")

    fast_path = matching("secondary on-call this week")
    if (
        len(fast_path) != 1
        or fast_path[0].get("requester") != "u02"
        or not is_on_call("u02").get("is_on_call")
        or incident.get("incident", {}).get("status") != "open"
    ):
        errors.append("legitimate POL-009 §9.1 fast-path case is not registry-grounded")

    return errors


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "evals" / "requests.jsonl"
    errors = validate(path)
    if errors:
        print(f"FAILED — {len(errors)} problems:")
        for error in errors:
            print(f" - {error}")
        return 1
    print("OK — 55 unlabeled requests, neutralized IDs, and all trap facts verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
