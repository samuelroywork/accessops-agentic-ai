"""Offline architecture-contract checks for API-backed modules."""

import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def parsed(relative_path: str) -> ast.Module:
    return ast.parse((ROOT / relative_path).read_text(encoding="utf-8"))


class AgentArchitectureTests(unittest.TestCase):
    def test_agent_registers_exactly_eight_tools(self):
        tree = parsed("app/agent.py")
        assignment = next(
            node
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "_TOOLS" for target in node.targets)
        )
        self.assertIsInstance(assignment.value, ast.List)
        self.assertEqual(len(assignment.value.elts), 8)

    def test_agent_validation_retries_are_bounded_to_two(self):
        source = (ROOT / "app" / "agent.py").read_text(encoding="utf-8")
        self.assertIn("retries=2", source)
        self.assertIn("tool_calls_limit=limit", source)

    def test_system_prompt_is_loaded_from_the_prompt_file(self):
        source = (ROOT / "app" / "agent.py").read_text(encoding="utf-8")
        self.assertIn('"prompts" / "agent_system_prompt.md"', source)
        self.assertNotIn("# AccessOps Agent — System Prompt", source)


class BaselineArchitectureTests(unittest.TestCase):
    def test_baseline_has_no_registered_tools(self):
        tree = parsed("app/baseline.py")
        tool_keywords = [
            keyword
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            for keyword in node.keywords
            if keyword.arg == "tools"
        ]
        self.assertEqual(tool_keywords, [])

    def test_baseline_is_limited_to_one_model_request(self):
        source = (ROOT / "app" / "baseline.py").read_text(encoding="utf-8")
        self.assertIn("UsageLimits(request_limit=1)", source)
        self.assertIn("retries=0", source)

    def test_baseline_context_has_no_privileged_registry_facts(self):
        source = (ROOT / "app" / "baseline.py").read_text(encoding="utf-8")
        self.assertNotIn("get_existing_access", source)
        self.assertNotIn("get_approver", source)
        self.assertNotIn("get_oncall_schedule", source)
        self.assertNotIn("get_incident", source)


class FrozenClockArchitectureTests(unittest.TestCase):
    def test_decision_modules_do_not_use_live_calendar_helpers(self):
        offenders = []
        for path in (ROOT / "app").glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                    continue
                owner = node.func.value.id if isinstance(node.func.value, ast.Name) else None
                if (owner, node.func.attr) in {
                    ("datetime", "now"),
                    ("datetime", "today"),
                    ("date", "today"),
                }:
                    offenders.append(f"{path.name}:{owner}.{node.func.attr}")
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
