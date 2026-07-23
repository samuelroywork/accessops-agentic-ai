"""Shared output-schema validation tests."""

import unittest

from pydantic import ValidationError

from app.models import AccessDecision


def values(**overrides):
    base = {
        "decision": "approve",
        "resource_id": "r-pay-logs",
        "environment": "dev",
        "permission_sets": ["PS-LOG-READ"],
        "approver": "auto",
        "expiry_days": 3,
        "cited_policies": ["POL-001 §1.1"],
        "missing_info": [],
        "reasoning": "The request follows the cited policy.",
    }
    base.update(overrides)
    return base


class AccessDecisionTests(unittest.TestCase):
    def test_all_four_decisions_are_supported(self):
        for decision in ("approve", "deny", "escalate", "needs_info"):
            with self.subTest(decision=decision):
                self.assertEqual(AccessDecision(**values(decision=decision)).decision, decision)

    def test_unknown_permission_set_is_rejected(self):
        with self.assertRaises(ValidationError):
            AccessDecision(**values(permission_sets=["PS-INVENTED"]))

    def test_malformed_clause_id_is_rejected(self):
        with self.assertRaises(ValidationError):
            AccessDecision(**values(cited_policies=["POL-1 section 1"]))

    def test_extra_fields_are_rejected(self):
        with self.assertRaises(ValidationError):
            AccessDecision(**values(grant_applied=True))


if __name__ == "__main__":
    unittest.main()
