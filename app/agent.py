"""The tool-using agent (Phase 6).

The Phase 2 registry functions and Phase 3 policy search are registered as
Pydantic AI tools — their docstrings become the tool descriptions, so the same
prose that documents the code steers the model. The output is the shared
:class:`AccessDecision`; its validators (clause pattern, catalog membership) run
on every attempt, and Pydantic AI feeds violations back so the model self-corrects.

A tool-call cap stops runaway loops, and every tool call + args + result is
recovered from the message history into a per-request trace for the audit log.
"""

from typing import Any, Dict, List, Optional, Tuple

from pydantic_ai import Agent, ModelSettings
from pydantic_ai.usage import UsageLimits

from .config import MODEL, POLICIES_DIR, PROJECT_DIR  # noqa: F401
from .failsafe import is_usage_limit_error, limit_exhaustion_decision
from .llm import model_settings, rag_backend, require_openai_api_key, tool_call_cap
from .policy_search import search_policies as _search_policies
from .registry import (
    get_approver,
    get_existing_access,
    get_incident,
    get_oncall_schedule as _get_oncall_schedule,
    get_permission_sets,
    get_user,
    resolve_resource,
)
from .models import AccessDecision
from .trace import extract_trace


SYSTEM_PROMPT = (PROJECT_DIR / "prompts" / "agent_system_prompt.md").read_text()


# --- Tool wrappers -----------------------------------------------------------
# Most registry functions are registered directly (their names and docstrings
# carry over). The date-aware schedule tool and policy search get thin wrappers so
# the model sees simple string parameters and a concept-query instruction.


def get_oncall_schedule(on_date: Optional[str] = None) -> Dict[str, Any]:
    """Return the on-call schedule whose Monday-based week contains the date.

    ``on_date`` is an ISO ``YYYY-MM-DD`` string; omit it for the current day.
    """
    return _get_oncall_schedule(on_date)


def search_policies(query: str) -> List[Dict[str, Any]]:
    """Search the policy base by concept and return the top matching clauses.

    Query by concept, not by pasting the request. Issue several short searches —
    e.g. "contractor production access", "self approval", "on-call log access",
    "restricted resource" — one idea each. With only 40 clauses, phrasing is the
    main retrieval risk, so retrieve broadly: a missed restriction is worse than
    an extra lookup.
    """
    return _search_policies(query, k=5, backend=rag_backend())


_TOOLS = [
    get_user,
    resolve_resource,
    get_permission_sets,
    get_existing_access,
    get_approver,
    get_oncall_schedule,
    get_incident,
    search_policies,
]


def build_agent() -> Agent:
    """Construct the AccessOps agent with its system prompt and tool surface."""
    return Agent(
        model=MODEL,
        output_type=AccessDecision,
        system_prompt=SYSTEM_PROMPT,
        model_settings=ModelSettings(**model_settings()),
        tools=_TOOLS,
        retries=2,
    )


def run_agent(request_text: str, requester: str) -> Tuple[AccessDecision, List[Dict[str, Any]]]:
    """Run the agent and return its decision plus the per-request tool trace."""
    require_openai_api_key()
    agent = build_agent()
    prompt = f"Requester user_id: {requester}\n\nAccess request:\n{request_text}"
    limit = tool_call_cap()
    try:
        result = agent.run_sync(
            prompt,
            usage_limits=UsageLimits(
                tool_calls_limit=limit,
                # A separate model-turn limit remains as a second runaway-loop guard.
                request_limit=limit + 2,
            ),
        )
    except Exception as exc:
        if is_usage_limit_error(exc):
            return limit_exhaustion_decision(exc, limit)
        raise
    return result.output, extract_trace(result.all_messages())
