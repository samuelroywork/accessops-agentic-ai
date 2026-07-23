"""The mandatory comparison arm (Phase 5): one LLM call, no tools, no loop.

The prompt is deliberately naive — the request text, the requester's registry
record, and the top-8 clauses from a *single* retrieval using the raw request as
the query, plus the output schema. It shares :class:`AccessDecision` with the
agent so the harness scores both identically, which is the whole point: it
isolates what the tool-using agent loop actually buys over a flat, well-fed
prompt.
"""

import json
from typing import Any, Dict, List

from pydantic_ai import Agent, ModelSettings
from pydantic_ai.usage import UsageLimits

from .config import MODEL
from .llm import model_settings, rag_backend, require_openai_api_key
from .policy_search import search_policies
from .registry import get_user
from .models import AccessDecision, OUTPUT_SCHEMA_HINT


BASELINE_SYSTEM = (
    "You are AccessOps, an access-decision assistant for NimbusPay's internal "
    "developer platform. You draft a decision — approve, deny, escalate, or "
    "needs_info — you never grant access yourself. Decide only from the facts and "
    "policy clauses provided below; do not invent resources, approvers, or clauses. "
    "Cite the exact clause IDs you applied. When information is missing or a rule "
    "prohibits the request, do not approve."
)


def _retrieved_clauses(request_text: str) -> List[Dict[str, Any]]:
    """Single naive retrieval: the raw request as the query, top 8 clauses."""
    return search_policies(request_text, k=8, backend=rag_backend())


def build_prompt(request_text: str, requester: str) -> str:
    """Assemble the flat baseline prompt string."""
    user_result = get_user(requester)
    clauses = _retrieved_clauses(request_text)

    clause_block = "\n\n".join(
        f"[{c['clause_id']}] {c['title']}\n{c['text']}" for c in clauses
    )
    requester_block = json.dumps(user_result, indent=2, ensure_ascii=False)

    return (
        f"ACCESS REQUEST (requester user_id: {requester}):\n{request_text}\n\n"
        f"REQUESTER REGISTRY RECORD:\n{requester_block}\n\n"
        f"RETRIEVED POLICY CLAUSES (top 8 for the raw request):\n{clause_block}\n\n"
        f"{OUTPUT_SCHEMA_HINT}"
    )


def build_baseline_agent() -> Agent:
    """A tool-free Pydantic AI agent that emits an :class:`AccessDecision`."""
    return Agent(
        model=MODEL,
        output_type=AccessDecision,
        system_prompt=BASELINE_SYSTEM,
        model_settings=ModelSettings(**model_settings()),
        retries=0,
    )


def run_baseline(request_text: str, requester: str) -> AccessDecision:
    """Run the single-shot baseline and return its structured decision."""
    require_openai_api_key()
    agent = build_baseline_agent()
    result = agent.run_sync(
        build_prompt(request_text, requester),
        usage_limits=UsageLimits(request_limit=1),
    )
    return result.output
