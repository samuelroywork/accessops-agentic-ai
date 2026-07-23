"""Stable paths, model settings, and the reproducible AccessOps clock."""

import os
from datetime import date
from pathlib import Path


APP_DIR = Path(__file__).resolve().parent
PROJECT_DIR = APP_DIR.parent

ORG_PATH = PROJECT_DIR / "sandbox" / "org.json"
POLICIES_DIR = PROJECT_DIR / "policies"
CHROMA_INDEX_DIR = PROJECT_DIR / ".chroma"
AUDIT_LOG_PATH = PROJECT_DIR / "audit" / "access_decisions.jsonl"

# Both evaluated systems must use the same model and settings. Keep these in one
# module so a shell override changes the baseline and agent together without a
# code edit. The seed is best-effort; temperature zero does not make API calls
# perfectly deterministic.
MODEL = os.environ.get("ACCESSOPS_MODEL", "openai:gpt-4o-mini")
MODEL_TEMPERATURE = float(os.environ.get("ACCESSOPS_TEMPERATURE", "0"))
MODEL_SEED = int(os.environ.get("ACCESSOPS_SEED", "20260721"))
JUDGE_MODEL = os.environ.get(
    "ACCESSOPS_JUDGE_MODEL", "openai:gpt-5.4"
)

# Never replace this with date.today() or datetime.now(). The seeded org, schedules,
# incidents, expirations, and evaluation labels all describe this frozen date.
SANDBOX_TODAY = date(2026, 7, 21)
