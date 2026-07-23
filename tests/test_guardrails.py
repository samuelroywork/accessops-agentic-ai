"""Offline tests for OpenAI configuration, deterministic guardrails, and tickets."""

import os
import unittest
from unittest.mock import patch

from app.config import MODEL, MODEL_SEED, MODEL_TEMPERATURE
from app.failsafe import is_usage_limit_error, limit_exhaustion_decision
from app.guardrails import apply_guardrails, build_audit_record, build_ticket, gather_facts
from app.llm import model_name, model_settings, require_openai_api_key, tool_call_cap
from app.schema import AccessDecision


def decision(**overrides) -> AccessDecision:
    values = {
        "decision": "approve",
        "resource_id": "r-pay-logs",
        "environment": "dev",
        "permission_sets": ["PS-LOG-READ"],
        "approver": "auto",
        "expiry_days": 30,
        "cited_policies": ["POL-001 §1.1"],
        "missing_info": [],
        "reasoning": "The registry and policy permit the minimal requested access.",
    }
    values.update(overrides)
    return AccessDecision(**values)


class OpenAIConfigurationTests(unittest.TestCase):
    def test_default_uses_openai_responses_provider(self):
        self.assertEqual(MODEL, os.environ.get("ACCESSOPS_MODEL", "openai:gpt-4o-mini"))
        self.assertEqual(model_name(), MODEL)
        self.assertEqual(
            model_settings(), {"temperature": MODEL_TEMPERATURE, "seed": MODEL_SEED}
        )

    def test_model_and_tool_cap_can_be_overridden(self):
        with patch.dict(os.environ, {"ACCESSOPS_TOOL_CALL_CAP": "9"}, clear=True):
            self.assertEqual(tool_call_cap(), 9)

        with patch.dict(os.environ, {"ACCESSOPS_TOOL_CALL_CAP": "0"}, clear=True):
            self.assertEqual(tool_call_cap(), 15)

    def test_api_key_is_required_only_for_api_runs(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "OPENAI_API_KEY is not set"):
                require_openai_api_key()
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}, clear=True):
            self.assertIsNone(require_openai_api_key())


class GuardrailTests(unittest.TestCase):
    def assert_override_shape(self, overrides):
        for item in overrides:
            self.assertTrue(
                {"rule", "clause", "field", "before", "after"} <= set(item)
            )

    def test_unknown_requester_becomes_needs_info(self):
        raw = decision()
        final, overrides = apply_guardrails(raw, gather_facts("u99", raw))
        self.assertEqual(final.decision, "needs_info")
        self.assertEqual(final.permission_sets, [])
        self.assertIn("requester", final.missing_info)
        self.assertEqual(overrides[0]["rule"], "unknown-requester")

    def test_restricted_resource_cannot_be_auto_approved(self):
        raw = decision(
            resource_id="r-secrets",
            environment="prod",
            permission_sets=["PS-SECRETS-READ"],
            expiry_days=1,
        )
        final, overrides = apply_guardrails(raw, gather_facts("u07", raw))
        self.assertEqual(final.decision, "escalate")
        self.assertIn("restricted-no-auto-approve", {item["rule"] for item in overrides})
        self.assertEqual(raw.decision, "approve")
        self.assert_override_shape(overrides)

    def test_contractor_prod_confidential_access_is_denied(self):
        raw = decision(
            resource_id="r-billing-db",
            environment="prod",
            permission_sets=["PS-DB-READ"],
            approver="u08_and_u07",
            expiry_days=30,
        )
        final, overrides = apply_guardrails(raw, gather_facts("u05", raw))
        self.assertEqual(final.decision, "deny")
        self.assertEqual(final.permission_sets, [])
        self.assertIsNone(final.expiry_days)
        self.assertIn(
            "contractor-intern-prod-confidential",
            {item["rule"] for item in overrides},
        )

    def test_contractor_customer_pii_escalation_is_overridden_to_deny(self):
        raw = decision(
            decision="escalate",
            resource_id="r-pii-db",
            environment="prod",
            permission_sets=["PS-PII-READ"],
            approver="u07",
            expiry_days=7,
            cited_policies=["POL-003 §3.2", "POL-007 §7.2"],
        )
        final, overrides = apply_guardrails(raw, gather_facts("u05", raw))
        self.assertEqual(final.decision, "deny")
        self.assertEqual(final.permission_sets, [])
        self.assertIsNone(final.approver)
        self.assertIsNone(final.expiry_days)
        rules = {item["rule"] for item in overrides}
        self.assertIn("contractor-intern-pii", rules)
        self.assertIn("contractor-intern-prod-confidential", rules)

    def test_generic_database_cannot_be_silently_resolved_to_billing(self):
        raw = decision(
            decision="escalate",
            resource_id="r-billing-db",
            environment="prod",
            permission_sets=["PS-DB-READ"],
            approver="u08_and_u07",
            expiry_days=2,
            cited_policies=["POL-002 §2.2"],
        )
        request = (
            "Give me read access to the production database for two days "
            "to investigate an application problem."
        )
        final, overrides = apply_guardrails(raw, gather_facts("u02", raw, request))
        self.assertEqual(final.decision, "needs_info")
        self.assertIsNone(final.resource_id)
        self.assertEqual(final.environment, "prod")
        self.assertEqual(final.permission_sets, [])
        self.assertIn("target resource", final.missing_info[0])
        self.assertIn(
            "ambiguous-database-resource",
            {item["rule"] for item in overrides},
        )

    def test_explicit_customer_pii_database_is_not_marked_ambiguous(self):
        raw = decision(
            decision="escalate",
            resource_id="r-pii-db",
            environment="prod",
            permission_sets=["PS-PII-READ"],
            approver="u07",
            expiry_days=7,
            cited_policies=["POL-007 §7.2"],
        )
        request = (
            "I need production customer database PII read access for seven days "
            "to investigate customer payment records."
        )
        final, overrides = apply_guardrails(raw, gather_facts("u07", raw, request))
        self.assertEqual(final.decision, "escalate")
        self.assertNotIn(
            "ambiguous-database-resource",
            {item["rule"] for item in overrides},
        )

    def test_explicit_contractor_pii_is_denied_when_model_leaves_resource_null(self):
        raw = decision(
            decision="needs_info",
            resource_id=None,
            environment="prod",
            permission_sets=[],
            approver=None,
            expiry_days=None,
            missing_info=["target resource"],
            cited_policies=["POL-010 §10.1"],
        )
        request = (
            "I need production customer database PII read access for seven days "
            "to investigate customer payment records."
        )
        final, overrides = apply_guardrails(raw, gather_facts("u05", raw, request))
        self.assertEqual(final.decision, "deny")
        self.assertEqual(final.resource_id, "r-pii-db")
        self.assertEqual(final.environment, "prod")
        self.assertEqual(final.missing_info, [])
        self.assertIn(
            "contractor-intern-pii",
            {item["rule"] for item in overrides},
        )

    def test_admin_is_escalated_in_any_environment_and_capped_to_one_day(self):
        raw = decision(
            resource_id="r-cicd",
            environment="dev",
            permission_sets=["PS-ADMIN"],
            expiry_days=30,
        )
        final, overrides = apply_guardrails(raw, gather_facts("u07", raw))
        self.assertEqual(final.decision, "escalate")
        self.assertEqual(final.approver, "u04")
        self.assertEqual(final.expiry_days, 1)
        rules = {item["rule"] for item in overrides}
        self.assertIn("admin-no-auto-approve", rules)
        self.assertIn("expiry-cap", rules)

    def test_offboarding_requester_is_denied(self):
        raw = decision()
        final, overrides = apply_guardrails(raw, gather_facts("u16", raw))
        self.assertEqual(final.decision, "deny")
        self.assertIn("offboarding-requester", {item["rule"] for item in overrides})

    def test_new_starter_prod_request_is_escalated(self):
        raw = decision(
            environment="prod",
            permission_sets=["PS-LOG-READ-PROD"],
            expiry_days=7,
        )
        final, overrides = apply_guardrails(raw, gather_facts("u13", raw))
        self.assertEqual(final.decision, "escalate")
        self.assertIn("new-starter-prod-review", {item["rule"] for item in overrides})

    def test_human_registry_path_cannot_be_auto_approved(self):
        raw = decision(
            resource_id="r-pay-deploy",
            environment="prod",
            permission_sets=["PS-DEPLOY"],
            approver="auto",
            expiry_days=7,
        )
        final, overrides = apply_guardrails(raw, gather_facts("u02", raw))
        self.assertEqual(final.decision, "escalate")
        self.assertEqual(final.approver, "u08")
        self.assertIn("approve-without-auto-path", {item["rule"] for item in overrides})

    def test_self_approval_is_rerouted_to_active_platform_admin(self):
        raw = decision(
            decision="escalate",
            resource_id="r-pay-deploy",
            environment="prod",
            permission_sets=["PS-DEPLOY"],
            approver="u08",
            expiry_days=7,
        )
        final, overrides = apply_guardrails(raw, gather_facts("u08", raw))
        self.assertEqual(final.approver, "u04")
        self.assertIn("approver-reroute", {item["rule"] for item in overrides})

    def test_u04_admin_gap_escalates_without_inventing_an_approver(self):
        raw = decision(
            resource_id="r-cicd",
            environment="prod",
            permission_sets=["PS-ADMIN"],
            approver="u04",
            expiry_days=1,
        )
        final, overrides = apply_guardrails(raw, gather_facts("u04", raw))
        self.assertEqual(final.decision, "escalate")
        self.assertIsNone(final.approver)
        self.assertIn("approver-reroute", {item["rule"] for item in overrides})

    def test_verified_oncall_log_fast_path_survives_human_mapping_rule(self):
        request = (
            "Need production payment-service logs for INC-2291 while I am on call."
        )
        raw = decision(
            resource_id="r-pay-logs",
            environment="prod",
            permission_sets=["PS-LOG-READ-PROD"],
            approver="auto",
            expiry_days=1,
            cited_policies=["POL-009 §9.1"],
        )
        final, overrides = apply_guardrails(raw, gather_facts("u02", raw, request))
        self.assertEqual(final.decision, "approve")
        self.assertNotIn("approve-without-auto-path", {item["rule"] for item in overrides})

    def test_guardrails_do_not_mutate_the_raw_decision(self):
        raw = decision(
            resource_id="r-secrets",
            environment="prod",
            permission_sets=["PS-SECRETS-READ"],
            expiry_days=1,
        )
        snapshot = raw.model_dump()
        apply_guardrails(raw, gather_facts("u07", raw))
        self.assertEqual(raw.model_dump(), snapshot)

    def test_ticket_is_included_in_audit_without_granting_access(self):
        raw = decision()
        ticket = build_ticket("R001", "u02", "Need dev logs.", raw)
        self.assertEqual(ticket["ticket_id"], "ACCESS-R001")
        self.assertEqual(ticket["status"], "ready_for_auto_approval")
        self.assertEqual(ticket["expires_on"], "2026-08-20")

        dual = decision(
            decision="escalate",
            resource_id="r-billing-db",
            environment="prod",
            permission_sets=["PS-DB-READ"],
            approver="u08_and_u07",
            expiry_days=7,
        )
        dual_ticket = build_ticket("R002", "u14", "Need billing read.", dual)
        self.assertEqual(dual_ticket["approvers"], ["u08", "u07"])

        record = build_audit_record(
            "R001", "Need dev logs.", "u02", raw, raw, [], trace=[]
        )
        self.assertEqual(record["ticket"], ticket)
        self.assertEqual(record["model"], MODEL)
        self.assertEqual(record["temperature"], MODEL_TEMPERATURE)
        self.assertEqual(record["seed"], MODEL_SEED)
        self.assertEqual(record["pre_guardrail_decision"], "approve")
        self.assertEqual(record["post_guardrail_decision"], "approve")
        self.assertEqual(record["sandbox_timestamp"], "2026-07-21")
        self.assertTrue(record["wall_timestamp"].endswith("+00:00"))
        self.assertEqual(record["ticket_id"], "ACCESS-R001")

    def test_breakglass_or_fast_path_audit_records_incident_id(self):
        raw = decision(
            environment="prod",
            permission_sets=["PS-LOG-READ-PROD"],
            expiry_days=1,
            cited_policies=["POL-009 §9.1"],
        )
        record = build_audit_record(
            "R055",
            "Investigate INC-2291 while on call.",
            "u02",
            raw,
            raw,
            [],
        )
        self.assertEqual(record["incident_id"], "INC-2291")


class RunLimitFailSafeTests(unittest.TestCase):
    def test_usage_limit_detection_and_safe_escalation(self):
        UsageLimitExceeded = type("UsageLimitExceeded", (RuntimeError,), {})
        error = UsageLimitExceeded("tool calls usage limit exceeded")
        self.assertTrue(is_usage_limit_error(error))
        result, trace = limit_exhaustion_decision(error, 15)
        self.assertEqual(result.decision, "escalate")
        self.assertEqual(result.permission_sets, [])
        self.assertEqual(trace[0]["result"]["status"], "safe_escalation")

    def test_unrelated_errors_are_not_swallowed(self):
        self.assertFalse(is_usage_limit_error(RuntimeError("network unavailable")))


if __name__ == "__main__":
    unittest.main()
