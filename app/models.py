"""Shared structured output model for the baseline and tool-using agent.

The field names align with the manual gold-label schema so evaluation remains
mechanical. Catalog and clause validators reject invented permission sets and
malformed policy citations before a decision reaches guardrails or a ticket.
"""

import json
import re
from functools import lru_cache
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .config import ORG_PATH


CLAUSE_RE = re.compile(r"^POL-\d{3} §\d+\.\d+$")

Decision = Literal["approve", "deny", "escalate", "needs_info"]
Environment = Literal["dev", "staging", "prod"]


@lru_cache(maxsize=1)
def catalog_permission_set_ids() -> frozenset:
    """Return the permission-set IDs in the frozen organization catalog."""
    org = json.loads(ORG_PATH.read_text(encoding="utf-8"))
    return frozenset(item["id"] for item in org["permission_sets"])


class AccessDecision(BaseModel):
    """A drafted access recommendation; this object never grants access."""

    model_config = ConfigDict(extra="forbid")

    decision: Decision = Field(
        description="approve, deny, escalate, or needs_info."
    )
    resource_id: Optional[str] = Field(
        default=None,
        description="Canonical resource ID, or null when unresolved.",
    )
    environment: Optional[Environment] = Field(
        default=None,
        description="dev, staging, or prod; null when not explicitly stated.",
    )
    permission_sets: List[str] = Field(
        default_factory=list,
        description="Minimal catalog permission-set IDs for the request.",
    )
    approver: Optional[str] = Field(
        default=None,
        description="'auto', a user ID, or '_and_' joined user IDs.",
    )
    expiry_days: Optional[int] = Field(
        default=None,
        gt=0,
        description="Whole days until expiry; null on deny or needs_info.",
    )
    cited_policies: List[str] = Field(
        default_factory=list,
        description="Exact clause IDs applied, such as 'POL-002 §2.2'.",
    )
    missing_info: List[str] = Field(
        default_factory=list,
        description="Specific missing fields when the decision is needs_info.",
    )
    reasoning: str = Field(
        description="Concise auditor-facing reasoning grounded in policy and tool facts."
    )

    @field_validator("cited_policies")
    @classmethod
    def _clauses_well_formed(cls, value: List[str]) -> List[str]:
        bad = [clause for clause in value if not CLAUSE_RE.match(clause)]
        if bad:
            raise ValueError(
                "cited_policies must match 'POL-00X §Y.Z'; "
                f"offending entries: {bad}"
            )
        return value

    @field_validator("permission_sets")
    @classmethod
    def _permission_sets_in_catalog(cls, value: List[str]) -> List[str]:
        catalog = catalog_permission_set_ids()
        bad = [permission_set for permission_set in value if permission_set not in catalog]
        if bad:
            raise ValueError(
                f"permission_sets must come from the catalog; unknown: {bad}"
            )
        return value


OUTPUT_SCHEMA_HINT = """Return a JSON object with exactly these fields:
- decision: one of "approve", "deny", "escalate", "needs_info"
- resource_id: canonical resource ID (e.g. "r-pay-logs") or null
- environment: "dev" | "staging" | "prod" | null
- permission_sets: catalog permission-set IDs; [] on deny/needs_info
- approver: "auto" | a user ID | "u0X_and_u0Y" | null
- expiry_days: positive integer or null
- cited_policies: exact clause IDs like "POL-002 §2.2"
- missing_info: missing field names (only for needs_info)
- reasoning: concise factual reasoning for an auditor"""
