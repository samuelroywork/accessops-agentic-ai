"""Minimal credential/model smoke test; makes exactly one model request."""

from pydantic_ai import Agent, ModelSettings
from pydantic_ai.usage import UsageLimits

from .config import MODEL
from .llm import model_settings, require_openai_api_key


def main() -> int:
    require_openai_api_key()
    agent = Agent(
        model=MODEL,
        system_prompt="Follow the user's output instruction exactly.",
        model_settings=ModelSettings(**model_settings()),
        retries=0,
    )
    result = agent.run_sync(
        "Reply with the single lowercase word ok",
        usage_limits=UsageLimits(request_limit=1),
    )
    answer = str(result.output).strip()
    print(answer)
    return 0 if answer.casefold() == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
