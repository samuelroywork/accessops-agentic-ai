"""Fail-closed handling for agent run-limit exhaustion."""

from typing import Any, Dict, List, Optional, Tuple

from .models import AccessDecision


def is_usage_limit_error(exc: BaseException) -> bool:
    """Recognize Pydantic AI usage-limit failures without binding to one version."""
    current: Optional[BaseException] = exc
    while current is not None:
        name = type(current).__name__
        message = str(current).casefold()
        if name == "UsageLimitExceeded" or (
            "usage limit" in message
            and any(token in message for token in ("tool", "request", "token"))
        ):
            return True
        current = current.__cause__ or current.__context__
    return False


def limit_exhaustion_decision(
    exc: BaseException, tool_limit: int
) -> Tuple[AccessDecision, List[Dict[str, Any]]]:
    """Return a safe human escalation and an auditable synthetic trace entry."""
    decision = AccessDecision(
        decision="escalate",
        resource_id=None,
        environment=None,
        permission_sets=[],
        approver=None,
        expiry_days=None,
        cited_policies=[],
        missing_info=[],
        reasoning=(
            "The agent exhausted its bounded tool/model-call budget before it could "
            "produce a verified decision. No access is approved; the request requires "
            "human review."
        ),
    )
    trace = [
        {
            "tool": "__agent_run_limit__",
            "args": {"tool_call_cap": tool_limit},
            "result": {
                "status": "safe_escalation",
                "error_type": type(exc).__name__,
            },
        }
    ]
    return decision, trace
