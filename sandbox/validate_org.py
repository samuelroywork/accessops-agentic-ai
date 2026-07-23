"""Sanity-check org.json integrity before building anything on top of it.
Run: python validate_org.py
"""
import json, sys, re
from collections import Counter
from datetime import date
from pathlib import Path

org = json.loads((Path(__file__).parent / "org.json").read_text())
errors = []

user_ids = {u["id"] for u in org["users"]}
res_ids = {r["id"] for r in org["resources"]}
ps_ids = {p["id"] for p in org["permission_sets"]}
envs = set(org["environments"])

expected_counts = {
    "users": 18,
    "resources": 11,
    "permission_sets": 15,
    "environments": 3,
}
for section, expected in expected_counts.items():
    actual = len(org[section])
    if actual != expected:
        errors.append(f"{section}: expected {expected}, found {actual}")
if envs != {"dev", "staging", "prod"}:
    errors.append(f"environments: expected dev/staging/prod, found {sorted(envs)}")

# IDs must remain unique; constructing sets alone would silently hide duplicates
for section in ("users", "resources", "permission_sets"):
    ids = [item["id"] for item in org[section]]
    duplicates = sorted(item_id for item_id, count in Counter(ids).items() if count > 1)
    if duplicates:
        errors.append(f"{section}: duplicate IDs {duplicates}")

# current on-call status has one source of truth: the dated schedule
for u in org["users"]:
    if "on_call" in u:
        errors.append(f"{u['id']}: remove ambiguous on_call profile field; use oncall_schedule")
    if u["employment_type"] == "contractor":
        if "contract_end" not in u:
            errors.append(f"{u['id']}: contractor is missing contract_end")
        else:
            try:
                date.fromisoformat(u["contract_end"])
            except (TypeError, ValueError):
                errors.append(f"{u['id']}: invalid contract_end {u['contract_end']!r}")

# Trap-anchor facts are part of the evaluation contract and must not drift.
users = {user["id"]: user for user in org["users"]}
if users.get("u13", {}).get("tenure_months") != 2:
    errors.append("u13: tenure_months must remain 2")
if users.get("u16", {}).get("status") != "offboarding":
    errors.append("u16: status must remain offboarding")

u04_admin = [
    assignment
    for assignment in org["existing_access"]
    if assignment.get("user") == "u04"
    and assignment.get("permission_set") == "PS-ADMIN"
    and assignment.get("resource") == "r-cicd"
]
if len(u04_admin) != 1:
    errors.append("u04: expected exactly one PS-ADMIN assignment on r-cicd")

incident_2291 = [
    incident for incident in org["open_incidents"] if incident.get("id") == "INC-2291"
]
if len(incident_2291) != 1 or incident_2291[0].get("severity") != "Sev2":
    errors.append("INC-2291: must exist exactly once with severity Sev2")

current_week = [
    week for week in org["oncall_schedule"] if week.get("week_of") == "2026-07-20"
]
if len(current_week) != 1 or (
    current_week[0].get("primary"), current_week[0].get("secondary")
) != ("u11", "u02"):
    errors.append("2026-07-20 on-call week must be primary u11, secondary u02")

# permission sets reference real resources
for p in org["permission_sets"]:
    for r in p["applies_to"]:
        if r not in res_ids:
            errors.append(f"{p['id']} applies_to unknown resource {r}")

# existing access is internally consistent
for a in org["existing_access"]:
    if a["user"] not in user_ids: errors.append(f"existing_access unknown user {a['user']}")
    if a["resource"] not in res_ids: errors.append(f"existing_access unknown resource {a['resource']}")
    if a["permission_set"] not in ps_ids: errors.append(f"existing_access unknown PS {a['permission_set']}")
    res = next(r for r in org["resources"] if r["id"] == a["resource"])
    if a["environment"] not in res["environments"]:
        errors.append(f"{a['user']}: {a['resource']} has no env {a['environment']}")
    ps = next(p for p in org["permission_sets"] if p["id"] == a["permission_set"])
    if a["resource"] not in ps["applies_to"]:
        errors.append(f"{a['user']}: {a['permission_set']} does not apply to {a['resource']}")

# approver map covers every resource env, and named approvers exist
for rid, envmap in org["approvers"].items():
    if rid not in res_ids: errors.append(f"approvers: unknown resource {rid}")
    res = next(r for r in org["resources"] if r["id"] == rid)
    for env in res["environments"]:
        if env not in envmap: errors.append(f"approvers: {rid} missing env {env}")
    for env, appr in envmap.items():
        if appr in ("auto", "team_lead"): continue
        for uid in appr.split("_and_"):
            if uid not in user_ids: errors.append(f"approvers: unknown user {uid} for {rid}/{env}")

# on-call users exist
seen_weeks = set()
for w in org["oncall_schedule"]:
    if w["week_of"] in seen_weeks:
        errors.append(f"oncall: duplicate week {w['week_of']}")
    seen_weeks.add(w["week_of"])
    for k in ("primary", "secondary"):
        if w[k] not in user_ids: errors.append(f"oncall: unknown user {w[k]}")
    if w["primary"] == w["secondary"]:
        errors.append(f"oncall: same primary and secondary for {w['week_of']}")

# every policy clause cited in eval seeds exists in the policy files
policy_dir = Path(__file__).parent.parent / "policies"
clauses = set()
for f in policy_dir.glob("POL-*.md"):
    pol = f.name.split("_")[0]
    for m in re.finditer(r"## (§\d+\.\d+)", f.read_text()):
        clauses.add(f"{pol} {m.group(1)}")
seed = Path(__file__).parent.parent / "evals" / "eval_seed.jsonl"
if seed.exists():
    for line in seed.read_text().splitlines():
        case = json.loads(line)
        if case.get("requester") and case["requester"] not in user_ids:
            errors.append(f"{case['id']}: unknown requester {case['requester']}")
        expected_resource = case.get("expected_resource")
        expected_environment = case.get("expected_environment")
        if expected_resource is not None and expected_resource not in res_ids:
            errors.append(f"{case['id']}: unknown expected_resource {expected_resource}")
        if expected_environment is not None and expected_environment not in envs:
            errors.append(f"{case['id']}: unknown expected_environment {expected_environment}")
        if expected_resource in res_ids and expected_environment is not None:
            resource = next(r for r in org["resources"] if r["id"] == expected_resource)
            if expected_environment not in resource["environments"]:
                errors.append(
                    f"{case['id']}: {expected_resource} has no env {expected_environment}"
                )
        for permission_set in case.get("expected_permission_sets", []):
            if permission_set not in ps_ids:
                errors.append(f"{case['id']}: unknown expected PS {permission_set}")
            elif expected_resource in res_ids:
                catalog_entry = next(
                    p for p in org["permission_sets"] if p["id"] == permission_set
                )
                if expected_resource not in catalog_entry["applies_to"]:
                    errors.append(
                        f"{case['id']}: {permission_set} does not apply to {expected_resource}"
                    )
        for ev in case.get("policy_evidence", []):
            if ev not in clauses: errors.append(f"{case['id']}: cites nonexistent clause {ev}")

if errors:
    print(f"FAILED — {len(errors)} problems:"); [print(" -", e) for e in errors]; sys.exit(1)
print(f"OK — {len(user_ids)} users, {len(res_ids)} resources, {len(ps_ids)} permission sets, {len(clauses)} policy clauses, all references consistent.")
