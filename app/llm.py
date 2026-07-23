"""OpenAI credentials and runtime helpers for the two LLM arms.

Both LLM arms use Pydantic AI's ``openai:`` provider, which routes through the
OpenAI Responses API and reads ``OPENAI_API_KEY`` from the environment. Model
selection and deterministic settings live in :mod:`app.config`.
"""

import os

from .config import MODEL, MODEL_SEED, MODEL_TEMPERATURE


def model_name() -> str:
    """Return the Pydantic AI model string for both LLM arms."""
    return MODEL


def model_settings() -> dict:
    """Return the shared, JSON-serializable model settings."""
    return {"temperature": MODEL_TEMPERATURE, "seed": MODEL_SEED}


def require_openai_api_key() -> None:
    """Fail early when the OpenAI environment variable is absent.

    The value is never returned, logged, written, or passed in application code;
    Pydantic AI reads it directly from the process environment.
    """
    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError(
            "OPENAI_API_KEY is not set. Export it in the shell before running "
            "the baseline, agent, or evaluation harness."
        )


def rag_backend() -> str:
    """Return the policy-retrieval backend: 'auto' (default), 'chroma', or 'fallback'."""
    return os.getenv("ACCESSOPS_RAG_BACKEND", "auto")


def tool_call_cap() -> int:
    """Maximum agent tool calls before the run is stopped (default 15)."""
    try:
        value = int(os.getenv("ACCESSOPS_TOOL_CALL_CAP", "15"))
    except ValueError:
        return 15
    return value if value > 0 else 15
