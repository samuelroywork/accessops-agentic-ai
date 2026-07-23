"""Shared decision entry point used by the demo and evaluation collector."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict

from .config import MODEL, MODEL_SEED, MODEL_TEMPERATURE
from .guardrails import (
    append_audit,
    apply_guardrails,
    build_audit_record,
    build_ticket,
    gather_facts,
)


SYSTEMS = {"baseline", "agent"}


def decide(
    system: str,
    request_id: str,
    request_text: str,
    requester: str,
    *,
    write_audit: bool = True,
) -> Dict[str, Any]:
    """Run one system, apply guardrails, and return a complete decision record.

    The baseline and agent intentionally converge here so evaluation and demos
    cannot accidentally use different guardrails, ticket shapes, or audit logic.
    """
    if system not in SYSTEMS:
        raise ValueError(f"system must be one of {sorted(SYSTEMS)}, got {system!r}")

    if system == "baseline":
        from .baseline import run_baseline

        raw = run_baseline(request_text, requester)
        trace = []
    else:
        from .agent import run_agent

        raw, trace = run_agent(request_text, requester)

    facts = gather_facts(requester, raw, request_text)
    final, overrides = apply_guardrails(raw, facts)
    ticket = build_ticket(request_id, requester, request_text, final, overrides)
    audit = build_audit_record(
        request_id,
        request_text,
        requester,
        raw,
        final,
        overrides,
        trace,
        system=system,
        model=MODEL,
        temperature=MODEL_TEMPERATURE,
        seed=MODEL_SEED,
    )
    if write_audit:
        append_audit(audit)

    return {
        "id": request_id,
        "system": system,
        "model": MODEL,
        "temperature": MODEL_TEMPERATURE,
        "seed": MODEL_SEED,
        "requester": requester,
        "request_text": request_text,
        "pre_guardrail": raw.model_dump(),
        "overrides": overrides,
        "final_decision": final.model_dump(),
        "tool_trace": trace,
        "ticket": ticket,
    }


def _run_batch(
    system: str,
    input_path: Path,
    output_path: Path,
    *,
    write_audit: bool,
) -> Dict[str, int]:
    """Run the same decision entry point sequentially over a JSONL case file."""
    rows = []
    for line_number, line in enumerate(input_path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{input_path}:{line_number}: invalid JSON ({exc})") from exc
        if not all(isinstance(row.get(key), str) and row[key] for key in ("id", "requester", "request_text")):
            raise ValueError(
                f"{input_path}:{line_number}: id, requester, and request_text must be non-empty strings"
            )
        rows.append(row)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    counts = {"total": len(rows), "completed": 0, "errors": 0}
    with output_path.open("a", encoding="utf-8") as handle:
        for row in rows:
            try:
                record = decide(
                    system,
                    row["id"],
                    row["request_text"],
                    row["requester"],
                    write_audit=write_audit,
                )
                record["error"] = None
            except Exception as exc:  # batch errors remain visible, not dropped
                counts["errors"] += 1
                record = {
                    "id": row["id"],
                    "system": system,
                    "requester": row["requester"],
                    "request_text": row["request_text"],
                    "error": f"{type(exc).__name__}: {exc}",
                }
            handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
            handle.flush()
            counts["completed"] += 1
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Run one AccessOps decision")
    parser.add_argument("--system", choices=sorted(SYSTEMS), default="agent")
    parser.add_argument("--id", default="DEMO")
    parser.add_argument("--requester")
    parser.add_argument("--request")
    parser.add_argument("--batch", type=Path, help="JSONL containing id/requester/request_text")
    parser.add_argument("--out", type=Path, help="append batch results to this JSONL file")
    parser.add_argument("--no-audit", action="store_true")
    args = parser.parse_args()
    try:
        if args.batch:
            output = args.out or Path("evals/results") / f"{args.system}_batch.jsonl"
            counts = _run_batch(
                args.system,
                args.batch,
                output,
                write_audit=not args.no_audit,
            )
            print(json.dumps({"output": str(output), **counts}, indent=2))
            return 4 if counts["errors"] else 0
        if not args.requester or not args.request:
            parser.error("single mode requires --requester and --request")
        result = decide(
            args.system,
            args.id,
            args.request,
            args.requester,
            write_audit=not args.no_audit,
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0
    except (FileNotFoundError, ValueError, RuntimeError, ImportError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
