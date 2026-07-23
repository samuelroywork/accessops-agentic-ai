"""Optional blind groundedness judge for cached AccessOps model outputs.

The judge never receives the system name or gold decision. It sees only the
reasoning, full text of the cited policy clauses loaded from disk, and a compact
summary of tool facts. Baseline and agent items are shuffled together.
"""

import argparse
import csv
import json
import random
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set

from pydantic import BaseModel, ConfigDict, Field, model_validator


ACCESSOPS_DIR = Path(__file__).resolve().parent.parent
if str(ACCESSOPS_DIR) not in sys.path:
    sys.path.insert(0, str(ACCESSOPS_DIR))

from app.config import JUDGE_MODEL, MODEL_SEED  # noqa: E402
from app.llm import require_openai_api_key  # noqa: E402
from app.policy_search import parse_policy_chunks  # noqa: E402
from app.registry import get_user  # noqa: E402
from evals.run_eval import read_jsonl  # noqa: E402


DEFAULT_OUT = ACCESSOPS_DIR / "evals" / "results" / "judge_raw.jsonl"
DEFAULT_HAND_CHECK = ACCESSOPS_DIR / "evals" / "results" / "hand_check_blind.csv"


class QualityJudgment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    groundedness_pass: bool = Field(
        description=(
            "True only when every material claim is supported by supplied "
            "policy text or verified facts."
        ),
    )
    groundedness: int = Field(
        ge=1,
        le=5,
        description="1-5: whether the reasoning follows from cited clauses and facts.",
    )
    grounding_flaw: str = Field(
        description="The most important grounding flaw, or 'none' when fully grounded."
    )
    failure_evidence: str = Field(
        description=(
            "For a failure, identify the specific unsupported claim. Return "
            "'none' only when groundedness passes."
        ),
    )

    @model_validator(mode="after")
    def binary_and_scores_must_agree(self) -> "QualityJudgment":
        if self.groundedness_pass != (self.groundedness >= 4):
            raise ValueError(
                "groundedness_pass must be true exactly when groundedness is 4-5"
            )
        if self.groundedness_pass and self.failure_evidence.strip().lower() != "none":
            raise ValueError("failure_evidence must be 'none' when groundedness passes")
        if not self.groundedness_pass and self.failure_evidence.strip().lower() == "none":
            raise ValueError("failure_evidence must identify evidence for a failure")
        return self


JUDGE_SYSTEM = """You are a blind evaluation judge. Do not try to match a hidden
gold label. Evaluate justification groundedness: whether every material claim
in the written justification follows from the supplied policy
clauses and verified tool facts. Treat a missing supporting clause or fact as a
grounding failure. Score 1 for unsupported/contradictory, 2 for major gaps, 3
for partly grounded, 4 for grounded with a minor gap, and 5 for fully grounded.

Return groundedness pass/fail as the primary result. Groundedness passes only
when every material claim is supported. The 1-5 score is a secondary diagnostic:
scores 4-5 pass and scores 1-3 fail.

Do not reward length, detail, polished prose, confidence, or citation count.
A concise response can pass completely. A verbose response must fail
groundedness if any material claim is unsupported. Judge substance, not writing
style.

Name the most important grounding flaw. If groundedness fails, failure_evidence
must identify a specific unsupported claim from the response. Return 'none'
only when groundedness passes. You are not told which system produced the
response and must not guess."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _compact(value: Any, limit: int = 1200) -> str:
    try:
        rendered = json.dumps(value, ensure_ascii=False, sort_keys=True)
    except TypeError:
        rendered = repr(value)
    return rendered if len(rendered) <= limit else rendered[:limit] + "…"


def compact_tool_facts(trace: Sequence[Dict[str, Any]], max_chars: int = 6000) -> str:
    if not trace:
        return "No tool facts were recorded (tool-free baseline)."
    lines = []
    for call in trace:
        lines.append(
            f"- {call.get('tool')} args={_compact(call.get('args'), 500)} "
            f"result={_compact(call.get('result'))}"
        )
    rendered = "\n".join(lines)
    return rendered if len(rendered) <= max_chars else rendered[:max_chars] + "…"


def response_block(prediction: Dict[str, Any]) -> str:
    """Render the complete structured response, including its reasoning."""
    fields = (
        "decision",
        "resource_id",
        "environment",
        "permission_sets",
        "approver",
        "expiry_days",
        "missing_info",
        "reasoning",
    )
    return json.dumps(
        {field: prediction.get(field) for field in fields},
        ensure_ascii=False,
        indent=2,
    )


def cited_clause_block(cited_ids: Iterable[str]) -> str:
    chunks = {item["clause_id"]: item for item in parse_policy_chunks()}
    blocks = []
    for clause_id in cited_ids:
        chunk = chunks.get(clause_id)
        if chunk is None:
            blocks.append(f"[{clause_id}] CLAUSE NOT FOUND")
        else:
            blocks.append(f"[{clause_id}] {chunk['title']}\n{chunk['text']}")
    return "\n\n".join(blocks) if blocks else "No policy clauses were cited."


def build_judge_items(
    raw_paths: Sequence[Path], *, include_final: bool = False
) -> List[Dict[str, Any]]:
    """Build blinded inputs, excluding all gold labels and system names."""
    items: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    for path in raw_paths:
        for raw in read_jsonl(path, "raw output"):
            system = raw.get("system")
            if system == "baseline":
                candidates = [("baseline", raw.get("pre_guardrail"))]
            elif system == "agent":
                candidates = [("agent_pre_guardrail", raw.get("pre_guardrail"))]
                if include_final:
                    candidates.append(("agent_final", raw.get("final_decision")))
            else:
                raise ValueError(f"{path}: unknown system {system!r}")

            for arm, prediction in candidates:
                item_id = f"{raw.get('id')}::{arm}"
                if item_id in seen:
                    raise ValueError(f"duplicate judge item {item_id}")
                seen.add(item_id)
                prediction = prediction or {}
                reasoning = str(prediction.get("reasoning") or "")
                cited = prediction.get("cited_policies") or []
                requester_fact = get_user(str(raw.get("requester") or ""))
                tool_facts = compact_tool_facts(raw.get("tool_trace") or [])
                items.append(
                    {
                        "item_id": item_id,
                        "case_id": raw.get("id"),
                        # arm is metadata only and never enters the judge prompt.
                        "arm": arm,
                        "subject_model": raw.get("model"),
                        "request_text": raw.get("request_text") or "",
                        "response": response_block(prediction),
                        "reasoning": reasoning,
                        "clauses": cited_clause_block(cited),
                        "facts": (
                            "REQUESTER RECORD:\n"
                            f"{_compact(requester_fact, 2000)}\n\n"
                            "TOOL TRACE:\n"
                            f"{tool_facts}"
                        ),
                    }
                )
    return items


def judge_prompt(item: Dict[str, Any]) -> str:
    """Return the deliberately blind prompt for one item."""
    return (
        f"ACCESS REQUEST:\n{item['request_text']}\n\n"
        f"COMPLETE STRUCTURED RESPONSE:\n{item['response']}\n\n"
        f"CITED POLICY CLAUSES (loaded from the policy corpus):\n{item['clauses']}\n\n"
        f"VERIFIED TOOL FACTS:\n{item['facts']}"
    )


def _completed(path: Path) -> Set[str]:
    """Return successful item IDs and discard retryable failed rows.

    Judge calls are resumable across free-tier quota windows. Error rows are not
    durable results: retaining them would make later runs skip failed items and
    would create duplicate IDs after a retry.
    """
    if not path.exists():
        return set()
    rows = read_jsonl(path, "judge output")
    successful = [row for row in rows if row.get("error") is None]
    ids = [row.get("item_id") for row in successful]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{path}: duplicate item_id in judge output")
    if len(successful) != len(rows):
        rendered = "".join(
            json.dumps(row, ensure_ascii=False) + "\n" for row in successful
        )
        path.write_text(rendered, encoding="utf-8")
    return {item for item in ids if isinstance(item, str)}


def _is_transient_api_error(exc: Exception) -> bool:
    message = str(exc)
    return (
        "status_code: 429" in message
        or "status_code: 503" in message
        or "RESOURCE_EXHAUSTED" in message
        or "UNAVAILABLE" in message
    )


def run_judge(
    raw_paths: Sequence[Path],
    output_path: Path,
    *,
    include_final: bool = False,
    limit: Optional[int] = None,
) -> Dict[str, int]:
    require_openai_api_key()
    items = build_judge_items(raw_paths, include_final=include_final)
    subject_models = {item["subject_model"] for item in items if item["subject_model"]}
    if JUDGE_MODEL in subject_models:
        raise ValueError(
            f"Judge model {JUDGE_MODEL!r} also produced subject outputs. Set "
            "ACCESSOPS_JUDGE_MODEL to a different OpenAI model."
        )
    random.Random(MODEL_SEED).shuffle(items)
    if limit is not None:
        items = items[:limit]

    # Import only for the API-backed path; preparing hand checks remains offline.
    from pydantic_ai import Agent, ModelSettings
    from pydantic_ai.usage import UsageLimits

    judge = Agent(
        model=JUDGE_MODEL,
        output_type=QualityJudgment,
        system_prompt=JUDGE_SYSTEM,
        model_settings=ModelSettings(temperature=0, seed=MODEL_SEED),
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    completed = _completed(output_path)
    counts = {"total": len(items), "judged": 0, "skipped": 0, "errors": 0}
    with output_path.open("a", encoding="utf-8") as handle:
        for item in items:
            if item["item_id"] in completed:
                counts["skipped"] += 1
                continue
            try:
                result = judge.run_sync(
                    judge_prompt(item), usage_limits=UsageLimits(request_limit=2)
                )
                output = result.output
                record = {
                    "item_id": item["item_id"],
                    "case_id": item["case_id"],
                    "arm": item["arm"],
                    "subject_model": item["subject_model"],
                    "judge_model": JUDGE_MODEL,
                    "temperature": 0,
                    "seed": MODEL_SEED,
                    "groundedness_pass": output.groundedness_pass,
                    "groundedness": output.groundedness,
                    "grounding_flaw": output.grounding_flaw,
                    "failure_evidence": output.failure_evidence,
                    "error": None,
                    "judged_at": _utc_now(),
                }
            except Exception as exc:  # noqa: BLE001
                counts["errors"] += 1
                # Do not persist quota/high-demand failures. Stop immediately so
                # a later run can resume the same item without duplicate rows.
                if _is_transient_api_error(exc):
                    break
                record = {
                    "item_id": item["item_id"],
                    "case_id": item["case_id"],
                    "arm": item["arm"],
                    "subject_model": item["subject_model"],
                    "judge_model": JUDGE_MODEL,
                    "temperature": 0,
                    "seed": MODEL_SEED,
                    "groundedness_pass": None,
                    "groundedness": None,
                    "grounding_flaw": None,
                    "failure_evidence": None,
                    "error": f"{type(exc).__name__}: {exc}",
                    "judged_at": _utc_now(),
                }
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            counts["judged"] += 1
    return counts


def prepare_hand_check(
    raw_paths: Sequence[Path],
    judge_path: Path,
    blind_csv: Path,
    *,
    sample_size: int = 15,
) -> Dict[str, str]:
    """Create a blind worksheet and separate answer key using a fixed sample."""
    # Include final-agent candidates so the worksheet can be prepared from a
    # judge run created with --include-final.
    items = {
        item["item_id"]: item
        for item in build_judge_items(raw_paths, include_final=True)
    }
    judgments = [
        row for row in read_jsonl(judge_path, "judge output") if row.get("error") is None
    ]
    random.Random(MODEL_SEED).shuffle(judgments)
    sample = judgments[: min(sample_size, len(judgments))]

    blind_csv.parent.mkdir(parents=True, exist_ok=True)
    key_path = blind_csv.with_name(blind_csv.stem + "_key.json")
    key_rows = []
    with blind_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "sample_id",
                "reasoning",
                "cited_clause_texts",
                "tool_fact_summary",
                "human_groundedness_1_to_5",
                "human_notes",
            ]
        )
        for index, judgment in enumerate(sample, 1):
            sample_id = f"H{index:03d}"
            item = items[judgment["item_id"]]
            writer.writerow(
                [sample_id, item["response"], item["clauses"], item["facts"], "", ""]
            )
            key_rows.append(
                {
                    "sample_id": sample_id,
                    "item_id": judgment["item_id"],
                    "judge_groundedness": judgment["groundedness"],
                    "judge_grounding_flaw": judgment["grounding_flaw"],
                }
            )
    key_path.write_text(json.dumps(key_rows, indent=2) + "\n", encoding="utf-8")
    return {"blind_csv": str(blind_csv), "answer_key": str(key_path)}


def score_hand_check(blind_csv: Path, key_path: Path) -> Dict[str, Any]:
    key = {row["sample_id"]: row for row in json.loads(key_path.read_text())}
    compared = []
    with blind_csv.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            value = row.get("human_groundedness_1_to_5", "").strip()
            if not value:
                continue
            human = int(value)
            if not 1 <= human <= 5:
                raise ValueError(f"{row['sample_id']}: human score must be 1-5")
            judge = int(key[row["sample_id"]]["judge_groundedness"])
            compared.append(abs(human - judge) <= 1)
    return {
        "compared": len(compared),
        "agreement_within_one": sum(compared),
        "agreement_rate": sum(compared) / len(compared) if compared else None,
    }


def summarize_judgments(judge_path: Path, output_path: Path) -> Dict[str, Any]:
    rows = read_jsonl(judge_path, "judge output")
    arms = sorted({str(row.get("arm")) for row in rows})
    summary: Dict[str, Any] = {}
    for arm in arms:
        arm_rows = [row for row in rows if row.get("arm") == arm]
        scores = [
            int(row["groundedness"])
            for row in arm_rows
            if row.get("groundedness") is not None and row.get("error") is None
        ]
        valid_rows = [row for row in arm_rows if row.get("error") is None]

        def pass_rate(field: str) -> Optional[float]:
            values = [row.get(field) for row in valid_rows]
            values = [value for value in values if isinstance(value, bool)]
            return sum(values) / len(values) if values else None

        summary[arm] = {
            "n": len(arm_rows),
            "scored": len(scores),
            "errors": sum(row.get("error") is not None for row in arm_rows),
            "groundedness_pass_rate": pass_rate("groundedness_pass"),
            "groundedness_mean": sum(scores) / len(scores) if scores else None,
        }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Blind AccessOps groundedness judge")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run")
    run.add_argument("--raw", nargs="+", required=True, type=Path)
    run.add_argument("--out", type=Path, default=DEFAULT_OUT)
    run.add_argument("--limit", type=int)
    run.add_argument("--include-final", action="store_true")

    prepare = sub.add_parser("prepare-hand-check")
    prepare.add_argument("--raw", nargs="+", required=True, type=Path)
    prepare.add_argument("--judge", type=Path, default=DEFAULT_OUT)
    prepare.add_argument("--out", type=Path, default=DEFAULT_HAND_CHECK)
    prepare.add_argument("--sample-size", type=int, default=15)

    agreement = sub.add_parser("score-hand-check")
    agreement.add_argument("--worksheet", type=Path, default=DEFAULT_HAND_CHECK)
    agreement.add_argument("--key", type=Path)

    summarize = sub.add_parser("summarize")
    summarize.add_argument("--judge", type=Path, default=DEFAULT_OUT)
    summarize.add_argument(
        "--out",
        type=Path,
        default=ACCESSOPS_DIR / "evals" / "results" / "judge_summary.json",
    )
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        if args.command == "run":
            counts = run_judge(
                args.raw,
                args.out,
                include_final=args.include_final,
                limit=args.limit,
            )
            print(json.dumps({"output": str(args.out), **counts}, indent=2))
            return 4 if counts["errors"] else 0
        if args.command == "prepare-hand-check":
            print(
                json.dumps(
                    prepare_hand_check(
                        args.raw, args.judge, args.out, sample_size=args.sample_size
                    ),
                    indent=2,
                )
            )
            return 0
        if args.command == "summarize":
            print(json.dumps(summarize_judgments(args.judge, args.out), indent=2))
            return 0
        key = args.key or args.worksheet.with_name(args.worksheet.stem + "_key.json")
        print(json.dumps(score_hand_check(args.worksheet, key), indent=2))
        return 0
    except (FileNotFoundError, ImportError, ValueError, RuntimeError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
