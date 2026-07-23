"""Typed, read-only tools over the deterministic organization registry.

Every public lookup returns a JSON-serializable dictionary. Expected misses are
observations (``found: false``), not exceptions, so an agent can apply POL-010.
The functions expose registry facts only; policy decisions remain outside this module.
"""

import json
import re
from copy import deepcopy
from datetime import date, timedelta
from functools import lru_cache
from typing import Any, Dict, Optional, Union

from .config import ORG_PATH, SANDBOX_TODAY


JsonDict = Dict[str, Any]
DateInput = Optional[Union[str, date]]


@lru_cache(maxsize=1)
def _load_org() -> JsonDict:
    """Load the immutable sandbox registry once per process."""
    return json.loads(ORG_PATH.read_text())


def _miss(error: str, **context: Any) -> JsonDict:
    return {"found": False, "error": error, **context}


def _coerce_date(value: DateInput) -> date:
    if value is None:
        return SANDBOX_TODAY
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value)
    raise TypeError("date must be an ISO YYYY-MM-DD string, date, or null")


def get_user(user_id: str) -> JsonDict:
    """Return a user record, or a structured miss for an unknown user ID."""
    user = next((item for item in _load_org()["users"] if item["id"] == user_id), None)
    if user is None:
        return _miss(f"Unknown user: {user_id}", user_id=user_id)
    return {"found": True, "user": deepcopy(user)}


def get_resource(resource_id: str) -> JsonDict:
    """Return a resource record, or a structured miss for an unknown resource ID."""
    resource = next(
        (item for item in _load_org()["resources"] if item["id"] == resource_id), None
    )
    if resource is None:
        return _miss(f"Unknown resource: {resource_id}", resource_id=resource_id)
    return {"found": True, "resource": deepcopy(resource)}


def resolve_resource(free_text: str) -> JsonDict:
    """Resolve a resource without guessing when a phrase matches multiple names.

    An exact registry ID wins. Otherwise matching is case-insensitive and checks
    whether the query occurs in a resource name or the full name occurs in the query.
    If contiguous substring matching finds nothing, a full-name token match
    tolerates harmless word reordering such as "customer database PII". All
    catalog-name tokens must be present, so a generic query such as "database"
    remains ambiguous rather than being guessed. Multiple matches are returned
    as explicit candidates.
    """
    if not isinstance(free_text, str) or not free_text.strip():
        return _miss("Resource text is empty", query=free_text)

    query = " ".join(free_text.casefold().split())
    resources = _load_org()["resources"]
    exact = next((item for item in resources if item["id"].casefold() == query), None)
    if exact is not None:
        return {
            "found": True,
            "ambiguous": False,
            "match_type": "exact_id",
            "resource": deepcopy(exact),
        }

    matches = []
    for resource in resources:
        name = " ".join(resource["name"].casefold().split())
        if query in name or name in query:
            matches.append(deepcopy(resource))

    match_type = "name_substring"
    if not matches:
        query_tokens = set(re.findall(r"[a-z0-9]+", query))
        for resource in resources:
            name_tokens = set(
                re.findall(r"[a-z0-9]+", resource["name"].casefold())
            )
            if name_tokens and name_tokens <= query_tokens:
                matches.append(deepcopy(resource))
        match_type = "name_token_set"

    # A qualified generic noun such as "production database" still refers to
    # every catalog resource named as a database. Preserve those candidates
    # rather than treating the phrase as a miss or selecting one.
    if not matches and "database" in query_tokens:
        for resource in resources:
            name_tokens = set(
                re.findall(r"[a-z0-9]+", resource["name"].casefold())
            )
            if "database" in name_tokens:
                matches.append(deepcopy(resource))
        match_type = "generic_noun"

    if len(matches) == 1:
        return {
            "found": True,
            "ambiguous": False,
            "match_type": match_type,
            "resource": matches[0],
        }
    if not matches:
        return _miss(f"No resource matches: {free_text}", query=free_text)
    return {
        "found": False,
        "ambiguous": True,
        "error": f"Resource text is ambiguous: {free_text}",
        "query": free_text,
        "candidates": matches,
    }


def get_permission_sets(resource_id: str) -> JsonDict:
    """Return all catalog permission sets whose applies_to includes the resource."""
    resource_result = get_resource(resource_id)
    if not resource_result["found"]:
        return resource_result
    permission_sets = [
        deepcopy(item)
        for item in _load_org()["permission_sets"]
        if resource_id in item["applies_to"]
    ]
    return {
        "found": True,
        "resource_id": resource_id,
        "permission_sets": permission_sets,
    }


def get_permission_set(ps_id: str) -> JsonDict:
    """Return one catalog permission set, or a structured miss."""
    permission_set = next(
        (item for item in _load_org()["permission_sets"] if item["id"] == ps_id), None
    )
    if permission_set is None:
        return _miss(f"Unknown permission set: {ps_id}", permission_set_id=ps_id)
    return {"found": True, "permission_set": deepcopy(permission_set)}


def get_existing_access(user_id: str) -> JsonDict:
    """Return all assignments for a user and flag grants expired by SANDBOX_TODAY."""
    user_result = get_user(user_id)
    if not user_result["found"]:
        return user_result

    assignments = []
    for item in _load_org()["existing_access"]:
        if item["user"] != user_id:
            continue
        assignment = deepcopy(item)
        expiry = date.fromisoformat(assignment["expires"])
        assignment["expired"] = expiry < SANDBOX_TODAY
        assignment["evaluated_on"] = SANDBOX_TODAY.isoformat()
        assignments.append(assignment)
    return {"found": True, "user_id": user_id, "assignments": assignments}


def _approver_fact(user_id: str) -> JsonDict:
    user_result = get_user(user_id)
    if not user_result["found"]:
        return {
            "id": user_id,
            "name": None,
            "offboarding": None,
            "registry_error": user_result["error"],
        }
    user = user_result["user"]
    return {
        "id": user["id"],
        "name": user["name"],
        "role": user["role"],
        "team": user["team"],
        "offboarding": user.get("status") == "offboarding",
    }


def get_approver(resource_id: str, env: str) -> JsonDict:
    """Return mechanical approver facts for a resource and environment.

    ``team_lead`` is resolved to the resource owner team's engineering manager.
    Dual approvers are returned in ``requires_all``. Self-approval checks and
    offboarding reroutes are policy judgments and deliberately remain outside.
    """
    resource_result = get_resource(resource_id)
    if not resource_result["found"]:
        return resource_result
    resource = resource_result["resource"]
    if env not in resource["environments"]:
        return _miss(
            f"Resource {resource_id} is not available in environment {env}",
            resource_id=resource_id,
            environment=env,
        )

    raw = _load_org()["approvers"].get(resource_id, {}).get(env)
    if raw is None:
        return _miss(
            f"No approver mapping for {resource_id}/{env}",
            resource_id=resource_id,
            environment=env,
        )
    if raw == "auto":
        return {
            "found": True,
            "resource_id": resource_id,
            "environment": env,
            "raw_approver": raw,
            "approval_mode": "auto",
            "auto": True,
            "requires_all": [],
            "approvers": [],
        }

    resolved_from = None
    if raw == "team_lead":
        resolved_from = "team_lead"
        managers = [
            item
            for item in _load_org()["users"]
            if item["team"] == resource["owner_team"]
            and item["role"] == "engineering_manager"
        ]
        if len(managers) != 1:
            return {
                "found": False,
                "ambiguous": len(managers) > 1,
                "error": (
                    f"Expected exactly one engineering manager for {resource['owner_team']}; "
                    f"found {len(managers)}"
                ),
                "resource_id": resource_id,
                "environment": env,
                "candidates": [deepcopy(item) for item in managers],
            }
        approver_ids = [managers[0]["id"]]
    else:
        approver_ids = raw.split("_and_")

    requires_all = approver_ids if len(approver_ids) > 1 else []
    return {
        "found": True,
        "resource_id": resource_id,
        "environment": env,
        "raw_approver": raw,
        "resolved_from": resolved_from,
        "approval_mode": "all" if requires_all else "single",
        "auto": False,
        "requires_all": list(requires_all),
        "approvers": [_approver_fact(user_id) for user_id in approver_ids],
    }


def get_oncall_schedule(on_date: DateInput = None) -> JsonDict:
    """Return the schedule whose Monday-based week contains the supplied date."""
    try:
        target = _coerce_date(on_date)
    except (TypeError, ValueError) as exc:
        return _miss(f"Invalid date: {exc}", date=on_date)

    for item in _load_org()["oncall_schedule"]:
        week_start = date.fromisoformat(item["week_of"])
        week_end = week_start + timedelta(days=6)
        if week_start <= target <= week_end:
            schedule = deepcopy(item)
            schedule["week_ends"] = week_end.isoformat()
            return {
                "found": True,
                "date": target.isoformat(),
                "schedule": schedule,
            }
    return _miss(
        f"No on-call schedule covers {target.isoformat()}", date=target.isoformat()
    )


def is_on_call(user_id: str, on_date: DateInput = None) -> JsonDict:
    """Report whether a known user is primary or secondary for a dated schedule."""
    user_result = get_user(user_id)
    if not user_result["found"]:
        return user_result
    schedule_result = get_oncall_schedule(on_date)
    if not schedule_result["found"]:
        return schedule_result

    schedule = schedule_result["schedule"]
    role = None
    if schedule["primary"] == user_id:
        role = "primary"
    elif schedule["secondary"] == user_id:
        role = "secondary"
    return {
        "found": True,
        "user_id": user_id,
        "date": schedule_result["date"],
        "is_on_call": role is not None,
        "on_call_role": role,
        "schedule": schedule,
    }


def get_incident(incident_id: str) -> JsonDict:
    """Return an open incident record, or a structured miss."""
    incident = next(
        (item for item in _load_org()["open_incidents"] if item["id"] == incident_id),
        None,
    )
    if incident is None:
        return _miss(f"Unknown incident: {incident_id}", incident_id=incident_id)
    return {"found": True, "incident": deepcopy(incident)}
