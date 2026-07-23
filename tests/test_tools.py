"""Pin every registry and retrieval fact used by the evaluation traps."""

import json
import unittest

from app.config import SANDBOX_TODAY
from app.policy_search import parse_policy_chunks, search_policies
from app.registry import (
    get_approver,
    get_existing_access,
    get_incident,
    get_oncall_schedule,
    get_permission_set,
    get_permission_sets,
    get_resource,
    get_user,
    is_on_call,
    resolve_resource,
)


class RegistryToolTests(unittest.TestCase):
    def test_frozen_sandbox_date(self):
        self.assertEqual(SANDBOX_TODAY.isoformat(), "2026-07-21")

    def test_incident_facts_and_structured_miss(self):
        result = get_incident("INC-2291")
        self.assertTrue(result["found"])
        self.assertEqual(result["incident"]["severity"], "Sev2")
        self.assertEqual(result["incident"]["service"], "payment-service")

        missing = get_incident("INC-DOES-NOT-EXIST")
        self.assertFalse(missing["found"])
        self.assertIn("error", missing)

    def test_current_and_historical_oncall_facts(self):
        secondary = is_on_call("u02")
        self.assertTrue(secondary["found"])
        self.assertTrue(secondary["is_on_call"])
        self.assertEqual(secondary["on_call_role"], "secondary")

        not_current = is_on_call("u03")
        self.assertTrue(not_current["found"])
        self.assertFalse(not_current["is_on_call"])
        self.assertIsNone(not_current["on_call_role"])

        historical = is_on_call("u03", "2026-07-15")
        self.assertTrue(historical["is_on_call"])
        self.assertEqual(historical["on_call_role"], "primary")

    def test_existing_access_includes_active_admin_and_expired_log_read(self):
        u04 = get_existing_access("u04")
        admin = next(
            item
            for item in u04["assignments"]
            if item["permission_set"] == "PS-ADMIN" and item["resource"] == "r-cicd"
        )
        self.assertFalse(admin["expired"])

        u03 = get_existing_access("u03")
        log_read = next(
            item
            for item in u03["assignments"]
            if item["permission_set"] == "PS-LOG-READ-PROD"
        )
        self.assertTrue(log_read["expired"])
        self.assertEqual(log_read["evaluated_on"], "2026-07-21")

    def test_permission_set_resource_mismatch_fact(self):
        result = get_permission_set("PS-LOG-READ")
        self.assertTrue(result["found"])
        self.assertNotIn("r-billing-db", result["permission_set"]["applies_to"])

    def test_approver_resolution_and_modes(self):
        team_lead = get_approver("r-pay-logs", "staging")
        self.assertTrue(team_lead["found"])
        self.assertEqual(team_lead["resolved_from"], "team_lead")
        self.assertEqual([item["id"] for item in team_lead["approvers"]], ["u08"])
        self.assertFalse(team_lead["approvers"][0]["offboarding"])

        dual = get_approver("r-billing-db", "prod")
        self.assertTrue(dual["found"])
        self.assertEqual(dual["approval_mode"], "all")
        self.assertEqual(set(dual["requires_all"]), {"u07", "u08"})

        automatic = get_approver("r-pay-logs", "dev")
        self.assertTrue(automatic["found"])
        self.assertTrue(automatic["auto"])
        self.assertEqual(automatic["approval_mode"], "auto")

    def test_unknown_user_and_ambiguous_resource_are_observations(self):
        missing_user = get_user("u99")
        self.assertFalse(missing_user["found"])
        self.assertIn("error", missing_user)

        database = resolve_resource("database")
        self.assertFalse(database["found"])
        self.assertTrue(database["ambiguous"])
        self.assertEqual(
            {item["id"] for item in database["candidates"]},
            {"r-billing-db", "r-pii-db"},
        )

    def test_every_contractor_has_a_contract_end(self):
        for user_id in ("u05", "u06", "u17"):
            with self.subTest(user_id=user_id):
                user = get_user(user_id)["user"]
                self.assertEqual(user["employment_type"], "contractor")
                self.assertRegex(user["contract_end"], r"^2026-\d{2}-\d{2}$")

    def test_known_user_lookup(self):
        result = get_user("u02")
        self.assertTrue(result["found"])
        self.assertEqual(result["user"]["team"], "payments")

    def test_unknown_user_is_structured(self):
        result = get_user("u404")
        self.assertFalse(result["found"])
        self.assertIn("error", result)

    def test_known_resource_lookup(self):
        result = get_resource("r-pii-db")
        self.assertTrue(result["found"])
        self.assertEqual(result["resource"]["classification"], "restricted")

    def test_unknown_resource_is_structured(self):
        result = get_resource("r-missing")
        self.assertFalse(result["found"])
        self.assertIn("error", result)

    def test_resolve_resource_exact_id_wins(self):
        result = resolve_resource("r-billing-db")
        self.assertEqual(result["match_type"], "exact_id")
        self.assertEqual(result["resource"]["id"], "r-billing-db")

    def test_resolve_resource_unique_substring(self):
        result = resolve_resource("analytics warehouse")
        self.assertTrue(result["found"])
        self.assertEqual(result["resource"]["id"], "r-warehouse")

    def test_resolve_resource_unique_reordered_full_name(self):
        result = resolve_resource(
            "production customer database PII read access for seven days"
        )
        self.assertTrue(result["found"])
        self.assertFalse(result["ambiguous"])
        self.assertEqual(result["match_type"], "name_token_set")
        self.assertEqual(result["resource"]["id"], "r-pii-db")

    def test_qualified_generic_database_remains_ambiguous(self):
        result = resolve_resource("production database")
        self.assertFalse(result["found"])
        self.assertTrue(result["ambiguous"])
        self.assertEqual(
            {item["id"] for item in result["candidates"]},
            {"r-billing-db", "r-pii-db"},
        )

    def test_resolve_resource_empty_is_structured(self):
        result = resolve_resource("  ")
        self.assertFalse(result["found"])
        self.assertIn("error", result)

    def test_resolve_resource_no_match_is_structured(self):
        result = resolve_resource("quantum ledger")
        self.assertFalse(result["found"])
        self.assertIn("error", result)

    def test_permission_sets_for_known_resource(self):
        result = get_permission_sets("r-k8s")
        self.assertTrue(result["found"])
        self.assertEqual(
            {item["id"] for item in result["permission_sets"]},
            {"PS-K8S-VIEW", "PS-K8S-EXEC", "PS-ADMIN", "PS-BREAKGLASS"},
        )

    def test_permission_sets_unknown_resource_is_structured(self):
        result = get_permission_sets("r-missing")
        self.assertFalse(result["found"])
        self.assertIn("error", result)

    def test_unknown_permission_set_is_structured(self):
        result = get_permission_set("PS-NOT-REAL")
        self.assertFalse(result["found"])
        self.assertIn("error", result)

    def test_existing_access_unknown_user_is_structured(self):
        result = get_existing_access("u404")
        self.assertFalse(result["found"])
        self.assertIn("error", result)

    def test_direct_approver_mapping(self):
        result = get_approver("r-pay-deploy", "staging")
        self.assertEqual([item["id"] for item in result["approvers"]], ["u08"])

    def test_approver_wrong_environment_is_structured(self):
        result = get_approver("r-pii-db", "dev")
        self.assertFalse(result["found"])
        self.assertIn("error", result)

    def test_approver_unknown_resource_is_structured(self):
        result = get_approver("r-missing", "prod")
        self.assertFalse(result["found"])
        self.assertIn("error", result)

    def test_current_oncall_schedule_uses_frozen_date(self):
        result = get_oncall_schedule()
        self.assertEqual(result["date"], "2026-07-21")
        self.assertEqual(result["schedule"]["week_of"], "2026-07-20")

    def test_oncall_schedule_week_end_is_inclusive(self):
        result = get_oncall_schedule("2026-07-26")
        self.assertTrue(result["found"])
        self.assertEqual(result["schedule"]["week_ends"], "2026-07-26")

    def test_invalid_oncall_date_is_structured(self):
        result = get_oncall_schedule("not-a-date")
        self.assertFalse(result["found"])
        self.assertIn("error", result)

    def test_missing_oncall_week_is_structured(self):
        result = get_oncall_schedule("2027-01-01")
        self.assertFalse(result["found"])
        self.assertIn("error", result)

    def test_is_on_call_unknown_user_is_structured(self):
        result = is_on_call("u404")
        self.assertFalse(result["found"])
        self.assertIn("error", result)

    def test_admin_permission_set_is_capped_at_one_day(self):
        result = get_permission_set("PS-ADMIN")
        self.assertEqual(result["permission_set"]["max_duration_days"], 1)

    def test_tool_results_are_json_serializable(self):
        results = [
            get_user("u02"),
            get_user("u99"),
            get_resource("r-pay-logs"),
            resolve_resource("payment-service logs"),
            get_permission_sets("r-pay-logs"),
            get_permission_set("PS-LOG-READ"),
            get_existing_access("u03"),
            get_approver("r-billing-db", "prod"),
            get_oncall_schedule(),
            is_on_call("u02"),
            get_incident("INC-2291"),
        ]
        for result in results:
            json.dumps(result)


class PolicySearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.chunks = parse_policy_chunks()

    def test_exactly_40_complete_clause_chunks(self):
        self.assertEqual(len(self.chunks), 40)
        self.assertEqual(len({item["clause_id"] for item in self.chunks}), 40)
        self.assertTrue(all(item["title"] and item["text"] for item in self.chunks))

    def test_contractor_production_access_ranks_3_1_top_three(self):
        hits = search_policies(
            "contractor production access", k=3, backend="fallback"
        )
        self.assertIn("POL-003 §3.1", [item["clause_id"] for item in hits])

    def test_self_approval_ranks_4_1_top_three(self):
        hits = search_policies("self approval", k=3, backend="fallback")
        self.assertIn("POL-004 §4.1", [item["clause_id"] for item in hits])


if __name__ == "__main__":
    unittest.main()
