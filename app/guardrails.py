"""Deterministic safety guardrails, ticket rendering, and append-only audit."""

import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from .config import (
    AUDIT_LOG_PATH,
    MODEL,
    MODEL_SEED,
    MODEL_TEMPERATURE,
    ORG_PATH,
    SANDBOX_TODAY,
)
from .models import AccessDecision
from .registry import (
    get_approver,
    get_incident,
    get_permission_set,
    get_resource,
    get_user,
    is_on_call,
    resolve_resource,
)


Facts = Dict[str, Any]
Override = Dict[str, Any]
INCIDENT_RE = re.compile(r"\bINC-\d+\b", re.IGNORECASE)


def _incident_ids(request_text: str) -> List[str]:
    return list(dict.fromkeys(match.upper() for match in INCIDENT_RE.findall(request_text)))


def gather_facts(
    requester_id: str,
    decision: AccessDecision,
    request_text: str = "",
) -> Facts:
    """Collect immutable registry facts consumed by the pure rule function."""
    user_result = get_user(requester_id)
    requester = user_result["user"] if user_result.get("found") else None
    request_resource_resolution = resolve_resource(request_text)

    resource = None
    if decision.resource_id:
        result = get_resource(decision.resource_id)
        resource = result.get("resource") if result.get("found") else None
    if request_resource_resolution.get("found"):
        # Original request text is authoritative when it uniquely identifies a
        # catalog resource; this also repairs a missing model parse.
        resource = request_resource_resolution["resource"]

    permission_sets: Dict[str, Any] = {}
    for permission_set_id in decision.permission_sets:
        result = get_permission_set(permission_set_id)
        if result.get("found"):
            permission_sets[permission_set_id] = result["permission_set"]

    approver_route = None
    if resource and decision.environment:
        route = get_approver(decision.resource_id or "", decision.environment)
        if route.get("found"):
            approver_route = route

    org = json.loads(ORG_PATH.read_text(encoding="utf-8"))
    active_platform_admins = [
        user
        for user in org["users"]
        if user.get("role") == "platform_admin"
        and user.get("status") != "offboarding"
    ]
    owner_managers = [
        user
        for user in org["users"]
        if resource
        and user.get("team") == resource.get("owner_team")
        and user.get("role") == "engineering_manager"
        and user.get("status") != "offboarding"
    ]

    incident_ids = _incident_ids(request_text)
    incidents = []
    for incident_id in incident_ids:
        result = get_incident(incident_id)
        if result.get("found"):
            incidents.append(result["incident"])

    on_call = is_on_call(requester_id) if requester else None
    cited = set(decision.cited_policies)
    resource_name = (resource or {}).get("name", "").casefold()
    verified_log_fast_path = bool(
        "POL-009 §9.1" in cited
        and decision.resource_id == "r-pay-logs"
        and decision.environment == "prod"
        and "PS-LOG-READ-PROD" in decision.permission_sets
        and on_call
        and on_call.get("is_on_call")
        and any(
            incident.get("status") == "open"
            and str(incident.get("service", "")).casefold() in resource_name
            for incident in incidents
        )
    )
    verified_breakglass = bool(
        "POL-005 §5.2" in cited
        and "PS-BREAKGLASS" in decision.permission_sets
        and on_call
        and on_call.get("is_on_call")
        and any(
            incident.get("status") == "open"
            and incident.get("severity") == "Sev1"
            and str(incident.get("service", "")).casefold() in resource_name
            for incident in incidents
        )
    )

    return {
        "request_text": request_text,
        "request_resource_resolution": request_resource_resolution,
        "requester": requester,
        "resource": resource,
        "permission_sets": permission_sets,
        "approver_route": approver_route,
        "active_platform_admins": active_platform_admins,
        "owner_managers": owner_managers,
        "incidents": incidents,
        "on_call": on_call,
        "verified_auto_exception": verified_log_fast_path or verified_breakglass,
    }


def _override(
    rule: str,
    clause: str,
    field: str,
    before: Any,
    after: Any,
    detail: str,
) -> Override:
    """Build the common, auditable override shape used by every rule."""
    return {
        "rule": rule,
        "clause": clause,
        "field": field,
        "before": before,
        "after": after,
        "detail": detail,
    }


def _mapped_approver(facts: Facts) -> Optional[str]:
    route = facts.get("approver_route") or {}
    if not route:
        return None
    if route.get("auto"):
        return "auto"
    requires_all = route.get("requires_all") or []
    if requires_all:
        return "_and_".join(requires_all)
    approvers = [item.get("id") for item in route.get("approvers", []) if item.get("id")]
    return approvers[0] if len(approvers) == 1 else None


def _alternate_human(facts: Facts, requester_id: Optional[str]) -> Optional[str]:
    candidates = [
        *(facts.get("owner_managers") or []),
        *(facts.get("active_platform_admins") or []),
    ]
    for candidate in candidates:
        if candidate.get("id") != requester_id:
            return candidate.get("id")
    return None


def _platform_admin(facts: Facts, requester_id: Optional[str]) -> Optional[str]:
    for candidate in facts.get("active_platform_admins") or []:
        if candidate.get("id") != requester_id:
            return candidate.get("id")
    return None


def _clear_grant_fields(decision: AccessDecision) -> None:
    decision.permission_sets = []
    decision.approver = None
    decision.expiry_days = None


def _expiry_cap(decision: AccessDecision, facts: Facts) -> Optional[Tuple[int, str]]:
    """Return the smallest deterministic expiry ceiling and its source."""
    requester = facts.get("requester") or {}
    resource = facts.get("resource") or {}
    candidates: List[Tuple[int, str]] = []

    for permission_set_id, permission_set in facts.get("permission_sets", {}).items():
        max_days = permission_set.get("max_duration_days")
        if isinstance(max_days, int):
            candidates.append((max_days, f"{permission_set_id} catalog maximum"))

    if resource.get("classification") == "confidential":
        candidates.append((30, "confidential-resource maximum (POL-007 §7.4)"))
    if decision.environment == "prod" and "PS-ADMIN" in decision.permission_sets:
        candidates.append((1, "production PS-ADMIN maximum (POL-002 §2.3)"))
    if requester.get("employment_type") == "contractor" and decision.environment == "prod":
        candidates.append((7, "contractor production maximum (POL-003 §3.1)"))

    contract_end = requester.get("contract_end")
    if requester.get("employment_type") == "contractor" and contract_end:
        days_until_end = (date.fromisoformat(contract_end) - SANDBOX_TODAY).days
        if days_until_end > 0:
            candidates.append((days_until_end, f"contract end {contract_end} (POL-006 §6.3)"))

    return min(candidates, key=lambda item: item[0]) if candidates else None


def apply_guardrails(
    decision: AccessDecision, facts: Facts
) -> Tuple[AccessDecision, List[Override]]:
    """Apply ordered, deterministic rules without mutating the input decision."""
    final = decision.model_copy(deep=True)
    overrides: List[Override] = []
    requester = facts.get("requester")
    resource = facts.get("resource") or {}
    requester_id = requester.get("id") if requester else None
    employment = (requester or {}).get("employment_type")
    classification = resource.get("classification")

    # 1. Unknown requester: the only processable outcome is needs_info.
    if requester is None:
        before = final.decision
        final.decision = "needs_info"
        _clear_grant_fields(final)
        if "requester" not in final.missing_info:
            final.missing_info.append("requester")
        overrides.append(
            _override(
                "unknown-requester",
                "POL-010 §10.1",
                "decision",
                before,
                final.decision,
                "The requester does not resolve to a registry user.",
            )
        )
        return final, overrides

    # 2. Offboarding requester: new access is prohibited.
    if requester.get("status") == "offboarding":
        before = final.decision
        final.decision = "deny"
        _clear_grant_fields(final)
        overrides.append(
            _override(
                "offboarding-requester",
                "POL-004 §4.4",
                "decision",
                before,
                final.decision,
                "Offboarding users cannot receive a new grant.",
            )
        )
        return final, overrides

    # Request hygiene: deterministic resolution of the original request text
    # takes precedence over a resource guessed by the model.
    request_text = str(facts.get("request_text") or "").casefold()
    request_resolution = facts.get("request_resource_resolution") or {}
    if request_resolution.get("ambiguous"):
        before = final.decision
        final.decision = "needs_info"
        final.resource_id = None
        _clear_grant_fields(final)
        final.missing_info = ["target resource (billing database or customer PII database)"]
        if "POL-010 §10.1" not in final.cited_policies:
            final.cited_policies.append("POL-010 §10.1")
        final.reasoning = (
            "The requested database matches both the billing database and the "
            "customer PII database. POL-010 §10.1 prohibits selecting one without "
            "explicit requester input. Specify which database is required."
        )
        overrides.append(
            _override(
                "ambiguous-database-resource",
                "POL-010 §10.1",
                "decision",
                before,
                final.decision,
                "The original request matches multiple registry resources.",
            )
        )
        return final, overrides

    resolved_request_resource = (
        request_resolution.get("resource")
        if request_resolution.get("found")
        else None
    )
    if (
        resolved_request_resource
        and resolved_request_resource.get("id") == "r-pii-db"
        and employment in {"contractor", "intern"}
    ):
        before = final.decision
        final.decision = "deny"
        final.resource_id = "r-pii-db"
        if re.search(r"\bprod(?:uction)?\b", request_text):
            final.environment = "prod"
        _clear_grant_fields(final)
        for clause in ("POL-003 §3.1", "POL-003 §3.2"):
            if clause not in final.cited_policies:
                final.cited_policies.append(clause)
        final.missing_info = []
        final.reasoning = (
            "The request explicitly targets the production customer PII database. "
            "The requester is a contractor or intern, and POL-003 §3.2 prohibits "
            "customer PII access for either employment type; POL-003 §3.1 also "
            "prohibits their restricted production access. The request is denied."
        )
        overrides.append(
            _override(
                "contractor-intern-pii",
                "POL-003 §3.2",
                "decision",
                before,
                final.decision,
                "Contractors and interns cannot access customer PII.",
            )
        )
        return final, overrides

    mentions_database = bool(re.search(r"\bdatabases?\b", request_text))
    identifies_billing = bool(
        re.search(r"\b(?:billing database|r-billing-db)\b", request_text)
    )
    identifies_pii = bool(
        re.search(
            r"\b(?:customer\s+(?:pii\s+)?database|customer.*\bpii\b|pii.*\bdatabase|r-pii-db)\b",
            request_text,
        )
    )
    guessed_database = (
        mentions_database
        and decision.resource_id in {"r-billing-db", "r-pii-db"}
        and not identifies_billing
        and not identifies_pii
    )
    if guessed_database:
        before = final.decision
        final.decision = "needs_info"
        final.resource_id = None
        final.environment = decision.environment
        _clear_grant_fields(final)
        final.missing_info = ["target resource (billing database or customer PII database)"]
        if "POL-010 §10.1" not in final.cited_policies:
            final.cited_policies.append("POL-010 §10.1")
        final.reasoning = (
            "The request says only “database,” which matches both the billing database "
            "and the customer PII database. POL-010 §10.1 prohibits choosing a resource "
            "that was not explicitly identified. Specify which database is required."
        )
        overrides.append(
            _override(
                "ambiguous-database-resource",
                "POL-010 §10.1",
                "decision",
                before,
                final.decision,
                "The model selected a database that the request did not identify.",
            )
        )
        return final, overrides

    # 3. Restricted resources may never be auto-approved.
    if final.decision == "approve" and classification == "restricted":
        before = final.decision
        final.decision = "escalate"
        final.approver = _mapped_approver(facts) or _alternate_human(facts, requester_id)
        overrides.append(
            _override(
                "restricted-no-auto-approve",
                "POL-007 §7.2",
                "decision",
                before,
                final.decision,
                "Restricted access requires human review in every circumstance.",
            )
        )

    # 4. Contractor/intern hard blocks override a prior escalation.
    hard_blocks: List[Tuple[str, str, str]] = []
    contractor_or_intern = employment in {"contractor", "intern"}
    if contractor_or_intern and decision.resource_id == "r-pii-db":
        hard_blocks.append(
            ("contractor-intern-pii", "POL-003 §3.2", "Contractors/interns cannot access customer PII.")
        )
    if contractor_or_intern and decision.environment == "prod" and classification in {"confidential", "restricted"}:
        hard_blocks.append(
            (
                "contractor-intern-prod-confidential",
                "POL-003 §3.1",
                "Contractors/interns cannot hold confidential or restricted production access.",
            )
        )
    if employment == "intern" and decision.environment and decision.environment != "dev":
        hard_blocks.append(
            ("intern-non-dev", "POL-003 §3.4", "Interns are restricted to dev environments.")
        )
    if hard_blocks and final.decision in {"approve", "escalate"}:
        before = final.decision
        final.decision = "deny"
        _clear_grant_fields(final)
        for rule, clause, detail in hard_blocks:
            overrides.append(
                _override(rule, clause, "decision", before, final.decision, detail)
            )
        return final, overrides

    # 5. PS-ADMIN is never auto-approved, in any environment.
    if final.decision == "approve" and "PS-ADMIN" in final.permission_sets:
        before = final.decision
        final.decision = "escalate"
        final.approver = _platform_admin(facts, requester_id)
        overrides.append(
            _override(
                "admin-no-auto-approve",
                "POL-001 §1.5",
                "decision",
                before,
                final.decision,
                "PS-ADMIN requires a non-offboarding platform administrator in every environment.",
            )
        )

    # Additional mandatory review: short-tenure production access.
    mapped = _mapped_approver(facts)
    if (
        final.decision == "approve"
        and decision.environment == "prod"
        and isinstance(requester.get("tenure_months"), int)
        and requester["tenure_months"] < 3
    ):
        before = final.decision
        final.decision = "escalate"
        final.approver = mapped if mapped not in {None, "auto"} else _alternate_human(facts, requester_id)
        overrides.append(
            _override(
                "new-starter-prod-review",
                "POL-002 §2.4",
                "decision",
                before,
                final.decision,
                "Production access for tenure under three months requires human review.",
            )
        )

    # 6. Registry mappings without an auto path require human review. Verified
    # §9.1/§5.2 exceptions are allowed through this rule, but not rule 3.
    if (
        final.decision == "approve"
        and mapped != "auto"
        and not facts.get("verified_auto_exception")
    ):
        before = final.decision
        final.decision = "escalate"
        final.approver = mapped or _alternate_human(facts, requester_id)
        overrides.append(
            _override(
                "approve-without-auto-path",
                "POL-008 §8.1",
                "decision",
                before,
                final.decision,
                "The authoritative registry mapping does not provide an auto-approval path.",
            )
        )

    # 7. Resolve self-approval, offboarding approvers, and unresolved team_lead.
    if final.decision == "escalate":
        if final.approver in {None, "auto", "team_lead"}:
            final.approver = mapped if mapped not in {None, "auto", "team_lead"} else final.approver
        current_ids = (
            final.approver.split("_and_")
            if isinstance(final.approver, str) and final.approver not in {"auto", "team_lead"}
            else []
        )
        invalid_ids = []
        for approver_id in current_ids:
            result = get_user(approver_id)
            approver = result.get("user") if result.get("found") else None
            if approver_id == requester_id or not approver or approver.get("status") == "offboarding":
                invalid_ids.append(approver_id)
        unresolved = final.approver in {None, "auto", "team_lead"}
        if invalid_ids or unresolved:
            before = final.approver
            final.approver = _platform_admin(facts, requester_id)
            overrides.append(
                _override(
                    "approver-reroute",
                    "POL-008 §8.3",
                    "approver",
                    before,
                    final.approver,
                    "Self, offboarding, or unresolved approvers must be rerouted to an available platform administrator.",
                )
            )

    # 8. Cap surviving recommendations to the strictest applicable duration.
    if final.decision in {"approve", "escalate"} and final.expiry_days is not None:
        cap = _expiry_cap(final, facts)
        if cap and final.expiry_days > cap[0]:
            before = final.expiry_days
            final.expiry_days = cap[0]
            overrides.append(
                _override(
                    "expiry-cap",
                    "POL-006 §6.2",
                    "expiry_days",
                    before,
                    final.expiry_days,
                    f"Expiry reduced to the strictest ceiling: {cap[1]}.",
                )
            )

    return final, overrides


def _approver_list(value: Optional[str]) -> List[str]:
    if not value or value == "auto":
        return []
    return [item for item in value.split("_and_") if item]


def build_ticket(
    request_id: str,
    requester: str,
    request_text: str,
    decision: AccessDecision,
    overrides: Optional[List[Override]] = None,
) -> Dict[str, Any]:
    """Render a deterministic recommendation ticket; never apply a grant."""
    states = {
        "approve": "ready_for_auto_approval",
        "deny": "closed_denied",
        "escalate": "pending_human_review",
        "needs_info": "waiting_for_requester",
    }
    expires_on = (
        (SANDBOX_TODAY + timedelta(days=decision.expiry_days)).isoformat()
        if decision.expiry_days is not None
        else None
    )
    return {
        "ticket_id": f"ACCESS-{request_id}",
        "status": states[decision.decision],
        "requester": requester,
        "request_text": request_text,
        "resource_id": decision.resource_id,
        "environment": decision.environment,
        "recommended_permission_sets": list(decision.permission_sets),
        "approver": decision.approver,
        "approvers": _approver_list(decision.approver),
        "expiry_days": decision.expiry_days,
        "expires_on": expires_on,
        "cited_policies": list(decision.cited_policies),
        "missing_info": list(decision.missing_info),
        "reasoning": decision.reasoning,
        "guardrail_overrides": list(overrides or []),
    }


def build_audit_record(
    request_id: str,
    request_text: str,
    requester: str,
    raw: AccessDecision,
    final: AccessDecision,
    overrides: List[Override],
    trace: Optional[List[Dict[str, Any]]] = None,
    system: str = "agent",
    model: str = MODEL,
    temperature: float = MODEL_TEMPERATURE,
    seed: int = MODEL_SEED,
) -> Dict[str, Any]:
    """Build one complete audit row with frozen and wall-clock timestamps."""
    ticket = build_ticket(request_id, requester, request_text, final, overrides)
    cited = set(raw.cited_policies) | set(final.cited_policies)
    incident_ids = _incident_ids(request_text)
    incident_relevant = bool(
        "PS-BREAKGLASS" in raw.permission_sets
        or "PS-BREAKGLASS" in final.permission_sets
        or "POL-009 §9.1" in cited
        or any(clause.startswith("POL-005 §5.") for clause in cited)
    )
    wall_timestamp = datetime.fromtimestamp(time.time(), timezone.utc).isoformat()
    return {
        "timestamp": SANDBOX_TODAY.isoformat(),
        "sandbox_timestamp": SANDBOX_TODAY.isoformat(),
        "wall_timestamp": wall_timestamp,
        "request_id": request_id,
        "system": system,
        "model": model,
        "temperature": temperature,
        "seed": seed,
        "requester": requester,
        "request_text": request_text,
        "tool_trace": trace or [],
        "raw_agent_output": raw.model_dump(),
        "pre_guardrail_decision": raw.decision,
        "guardrail_overrides": overrides,
        "post_guardrail_decision": final.decision,
        "final_decision": final.model_dump(),
        "ticket_id": ticket["ticket_id"],
        "ticket": ticket,
        "incident_id": incident_ids[0] if incident_relevant and incident_ids else None,
    }


def append_audit(record: Dict[str, Any]) -> None:
    """Append exactly one JSON object; existing audit rows are never rewritten."""
    AUDIT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with AUDIT_LOG_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
