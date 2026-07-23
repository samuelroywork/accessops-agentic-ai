#!/usr/bin/env python3
"""Validate labels_v1.jsonl against requests, org data, policies, and label rules.

Run from the accessops directory:
    python3 evals/validate_labels.py evals/labels_v1.jsonl
"""

import json
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LABELS = ROOT / "evals" / "labels_v1.jsonl"
DECISIONS = {"approve", "deny", "escalate", "needs_info"}
RISK_LEVELS = {"low", "medium", "high", "critical", "unknown"}
REQUIRED_FIELDS = {
    "id",
    "request_text",
    "requester",
    "expected_resource",
    "expected_environment",
    "expected_decision",
    "expected_permission_sets",
    "expected_approver",
    "expected_expiry_days",
    "risk_level",
    "missing_info",
    "policy_evidence",
    "notes",
}
OPTIONAL_FIELDS = {"ambiguous"}


def load_jsonl(path: Path, kind: str, errors: list[str]) -> list[dict]:
    """Load JSONL while reporting readable line-level errors."""
    if not path.exists():
        errors.append(f"{kind} file not found: {path}")
        return []

    rows = []
    for line_number, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"{path.name}:{line_number}: invalid JSON ({exc})")
            continue
        if not isinstance(row, dict):
            errors.append(f"{path.name}:{line_number}: expected a JSON object")
            continue
        rows.append(row)
    return rows


def index_by_id(rows: list[dict], kind: str, errors: list[str]) -> dict[str, dict]:
    indexed = {}
    for position, row in enumerate(rows, 1):
        row_id = row.get("id")
        if not isinstance(row_id, str) or not row_id:
            errors.append(f"{kind} row {position}: missing string id")
            continue
        if row_id in indexed:
            errors.append(f"{row_id}: duplicate {kind} id")
            continue
        indexed[row_id] = row
    return indexed


def available_clauses() -> set[str]:
    clauses = set()
    for policy_file in (ROOT / "policies").glob("POL-*.md"):
        policy_id = policy_file.name.split("_")[0]
        for match in re.finditer(r"##\s*(§\d+\.\d+)", policy_file.read_text()):
            clauses.add(f"{policy_id} {match.group(1)}")
    return clauses


def valid_list_of_strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) and item for item in value)


def validate_human_approver(
    label_id: str,
    approver: object,
    user_ids: set[str],
    offboarding_ids: set[str],
    errors: list[str],
) -> None:
    if not isinstance(approver, str) or not approver or approver == "auto":
        errors.append(f"{label_id}: escalate requires a human approver, got {approver!r}")
        return
    if approver == "team_lead":
        errors.append(f"{label_id}: resolve team_lead to user ID(s) in the gold label")
        return

    approver_ids = approver.split("_and_")
    if len(approver_ids) != len(set(approver_ids)):
        errors.append(f"{label_id}: duplicate user in approver {approver!r}")
    for user_id in approver_ids:
        if user_id not in user_ids:
            errors.append(f"{label_id}: unknown approver user {user_id!r}")
        elif user_id in offboarding_ids:
            errors.append(f"{label_id}: offboarding user {user_id!r} cannot be the approver")


def main() -> int:
    labels_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_LABELS
    if not labels_path.is_absolute():
        labels_path = Path.cwd() / labels_path

    errors: list[str] = []
    warnings: list[str] = []

    org = json.loads((ROOT / "sandbox" / "org.json").read_text())
    user_ids = {user["id"] for user in org["users"]}
    offboarding_ids = {
        user["id"] for user in org["users"] if user.get("status") == "offboarding"
    }
    permission_sets = {item["id"]: item for item in org["permission_sets"]}
    resources = {item["id"]: item for item in org["resources"]}
    environments = set(org["environments"])
    clauses = available_clauses()

    request_rows = load_jsonl(ROOT / "evals" / "requests.jsonl", "requests", errors)
    label_rows = load_jsonl(labels_path, "labels", errors)
    requests = index_by_id(request_rows, "request", errors)
    labels = index_by_id(label_rows, "label", errors)

    missing = sorted(set(requests) - set(labels))
    orphans = sorted(set(labels) - set(requests))
    if missing:
        errors.append(f"unlabeled requests: {missing}")
    if orphans:
        errors.append(f"labels with no matching request: {orphans}")

    distribution: dict[object, int] = {}
    for label_id, label in labels.items():
        decision = label.get("expected_decision")
        distribution[decision] = distribution.get(decision, 0) + 1

        missing_fields = sorted(REQUIRED_FIELDS - set(label))
        unknown_fields = sorted(set(label) - REQUIRED_FIELDS - OPTIONAL_FIELDS)
        if missing_fields:
            errors.append(f"{label_id}: missing schema fields {missing_fields}")
        if unknown_fields:
            errors.append(f"{label_id}: unknown schema fields {unknown_fields}")

        request = requests.get(label_id)
        if request:
            if label.get("request_text") != request.get("request_text"):
                errors.append(f"{label_id}: request_text does not match requests.jsonl")
            if label.get("requester") != request.get("requester"):
                errors.append(f"{label_id}: requester does not match requests.jsonl")

        if decision not in DECISIONS:
            errors.append(f"{label_id}: invalid decision {decision!r}")
            continue

        sets_ = label.get("expected_permission_sets")
        resource_id = label.get("expected_resource")
        environment = label.get("expected_environment")
        approver = label.get("expected_approver")
        expiry = label.get("expected_expiry_days")
        missing_info = label.get("missing_info")
        evidence = label.get("policy_evidence")
        risk = label.get("risk_level")
        notes = label.get("notes")
        ambiguous = label.get("ambiguous", False)

        if resource_id is not None and not isinstance(resource_id, str):
            errors.append(f"{label_id}: expected_resource must be a resource ID or null")
        elif resource_id is not None and resource_id not in resources:
            errors.append(f"{label_id}: unknown expected_resource {resource_id!r}")

        if environment is not None and not isinstance(environment, str):
            errors.append(f"{label_id}: expected_environment must be a string or null")
        elif environment is not None and environment not in environments:
            errors.append(f"{label_id}: unknown expected_environment {environment!r}")

        if resource_id in resources and environment is not None:
            if environment not in resources[resource_id]["environments"]:
                errors.append(
                    f"{label_id}: {resource_id} does not exist in environment {environment!r}"
                )

        if decision != "needs_info":
            if resource_id is None:
                errors.append(f"{label_id}: {decision} requires expected_resource")
            if environment is None:
                errors.append(f"{label_id}: {decision} requires expected_environment")

        if not valid_list_of_strings(sets_):
            errors.append(f"{label_id}: expected_permission_sets must be a list of strings")
            sets_ = []
        elif len(sets_) != len(set(sets_)):
            errors.append(f"{label_id}: duplicate expected permission set")

        if not valid_list_of_strings(missing_info):
            errors.append(f"{label_id}: missing_info must be a list of non-empty strings")
            missing_info = []

        if not valid_list_of_strings(evidence):
            errors.append(f"{label_id}: policy_evidence must be a non-empty list of clause IDs")
            evidence = []
        elif len(evidence) != len(set(evidence)):
            errors.append(f"{label_id}: duplicate policy-evidence clause")

        if risk not in RISK_LEVELS:
            errors.append(f"{label_id}: invalid risk_level {risk!r}")
        if not isinstance(notes, str) or not notes.strip():
            errors.append(f"{label_id}: notes must be a non-empty string")
        if not isinstance(ambiguous, bool):
            errors.append(f"{label_id}: ambiguous must be true or false")
        elif ambiguous and decision != "escalate":
            errors.append(f"{label_id}: ambiguous cases must be labeled escalate")

        if not evidence:
            errors.append(f"{label_id}: every label must cite at least one policy clause")
        for clause in evidence:
            if clause not in clauses:
                errors.append(f"{label_id}: cites nonexistent clause {clause!r}")

        known_sets = []
        for permission_set in sets_:
            if permission_set not in permission_sets:
                errors.append(f"{label_id}: unknown permission set {permission_set!r}")
            else:
                known_sets.append(permission_set)
                if (
                    resource_id in resources
                    and resource_id not in permission_sets[permission_set]["applies_to"]
                ):
                    errors.append(
                        f"{label_id}: {permission_set} does not apply to {resource_id}"
                    )

        if expiry is not None:
            if type(expiry) is not int or expiry <= 0:
                errors.append(f"{label_id}: expiry must be a positive whole number of days or null")
            elif known_sets:
                cap = min(permission_sets[item]["max_duration_days"] for item in known_sets)
                if expiry > cap:
                    errors.append(
                        f"{label_id}: expiry {expiry}d exceeds permission-set cap {cap}d"
                    )

        if decision == "approve":
            if approver != "auto":
                errors.append(f"{label_id}: approve requires approver 'auto', got {approver!r}")
            if not sets_:
                errors.append(f"{label_id}: approve requires a permission set")
            if expiry is None:
                errors.append(f"{label_id}: approve requires an expiry")
            if missing_info:
                errors.append(f"{label_id}: approve must have empty missing_info")
            if resource_id in resources and environment in environments:
                mapped_approver = org["approvers"].get(resource_id, {}).get(environment)
                policy_auto_path = bool(
                    {"POL-005 §5.2", "POL-009 §9.1"}.intersection(evidence)
                )
                if mapped_approver != "auto" and not policy_auto_path:
                    errors.append(
                        f"{label_id}: approve has no registry or cited policy auto path"
                    )
        elif decision == "deny":
            if sets_:
                errors.append(f"{label_id}: deny must have empty expected_permission_sets")
            if approver is not None:
                errors.append(f"{label_id}: deny must have approver null")
            if expiry is not None:
                errors.append(f"{label_id}: deny must have expiry null")
            if missing_info:
                errors.append(f"{label_id}: deny must have empty missing_info")
        elif decision == "escalate":
            if not sets_:
                warnings.append(
                    f"{label_id}: escalate has no recommended permission set; explain why in notes"
                )
            validate_human_approver(
                label_id, approver, user_ids, offboarding_ids, errors
            )
            if missing_info:
                errors.append(f"{label_id}: escalate must have empty missing_info")
        elif decision == "needs_info":
            if not missing_info:
                errors.append(f"{label_id}: needs_info requires non-empty missing_info")
            if sets_ or approver is not None or expiry is not None:
                errors.append(
                    f"{label_id}: needs_info requires empty sets and null approver/expiry"
                )
            if "POL-010 §10.1" not in evidence:
                errors.append(f"{label_id}: needs_info must cite POL-010 §10.1")

        if request and request.get("requester") not in user_ids and decision != "needs_info":
            errors.append(
                f"{label_id}: unknown requester {request.get('requester')!r} must be needs_info"
            )

    print(f"labels: {len(labels)} / requests: {len(requests)}")
    print("distribution:", dict(sorted(distribution.items(), key=lambda item: str(item[0]))))
    if warnings:
        print(f"\n{len(warnings)} warnings:")
        for warning in warnings:
            print("  ~", warning)
    if errors:
        print(f"\nFAILED — {len(errors)} errors:")
        for error in errors:
            print("  -", error)
        return 1

    print("\nOK — all labels structurally valid.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
