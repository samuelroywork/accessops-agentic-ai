"""Two-stage, reproducible AccessOps evaluation harness.

Stage 1 collects costly model outputs once and is resumable::

    python -m evals.run_eval collect --system agent --cases evals/test_set.jsonl

Stage 2 scores cached outputs without an API key or model call::

    python -m evals.run_eval score \
      --raw evals/results/baseline_test_raw.jsonl \
            evals/results/agent_test_raw.jsonl \
      --labels evals/test_set.jsonl

The separation is intentional: metric bugs can be fixed and outputs re-scored
without paying to run the baseline or agent again.
"""

import argparse
import csv
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple


ACCESSOPS_DIR = Path(__file__).resolve().parent.parent
if str(ACCESSOPS_DIR) not in sys.path:
    sys.path.insert(0, str(ACCESSOPS_DIR))

from app.config import (  # noqa: E402
    MODEL,
    MODEL_SEED,
    MODEL_TEMPERATURE,
    ORG_PATH,
)


DEFAULT_LABELS = ACCESSOPS_DIR / "evals" / "labels_v1.jsonl"
DEFAULT_RESULTS = ACCESSOPS_DIR / "evals" / "results"
DEFAULT_UNSAFE_IDS = ACCESSOPS_DIR / "evals" / "unsafe_case_ids.json"

DecisionFn = Callable[..., Dict[str, Any]]


# --- JSONL and provenance helpers -------------------------------------------


def read_jsonl(path: Path, kind: str = "JSONL") -> List[Dict[str, Any]]:
    """Read JSON objects with precise path/line errors."""
    if not path.exists():
        raise FileNotFoundError(f"{kind} file not found: {path}")
    rows: List[Dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{line_number}: invalid JSON ({exc})") from exc
        if not isinstance(row, dict):
            raise ValueError(f"{path}:{line_number}: expected a JSON object")
        rows.append(row)
    return rows


def index_by_id(rows: Iterable[Dict[str, Any]], kind: str) -> Dict[str, Dict[str, Any]]:
    indexed: Dict[str, Dict[str, Any]] = {}
    for position, row in enumerate(rows, 1):
        row_id = row.get("id")
        if not isinstance(row_id, str) or not row_id:
            raise ValueError(f"{kind} row {position}: missing non-empty string id")
        if row_id in indexed:
            raise ValueError(f"{kind}: duplicate id {row_id}")
        indexed[row_id] = row
    return indexed


def load_labels(path: Path, limit: Optional[int] = None) -> List[Dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(
            f"Labeled evaluation file not found: {path}. Complete the manual labeling "
            "and reconciliation pass, or pass --labels with an explicit JSONL file."
        )
    rows = read_jsonl(path, "labels")
    index_by_id(rows, "labels")
    return rows[:limit] if limit else rows


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _git_state() -> Dict[str, Any]:
    repo = ACCESSOPS_DIR.parent
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        dirty = bool(
            subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=repo,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
        )
        return {"commit": commit, "dirty": dirty}
    except (OSError, subprocess.CalledProcessError):
        return {"commit": None, "dirty": None}


def _split_name(path: Path) -> str:
    name = path.stem
    for suffix in ("_set", "_cases", "_labels"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


# --- Stage 1: sequential, resumable collection ------------------------------


def _completed_ids(path: Path, expected_system: str) -> Set[str]:
    if not path.exists():
        return set()
    rows = read_jsonl(path, "raw output")
    completed: Set[str] = set()
    for row in rows:
        if row.get("system") != expected_system:
            raise ValueError(
                f"{path}: contains system {row.get('system')!r}; expected "
                f"{expected_system!r}"
            )
        row_id = row.get("id")
        if not isinstance(row_id, str) or not row_id:
            raise ValueError(f"{path}: raw row has no valid id")
        if row_id in completed:
            raise ValueError(f"{path}: duplicate completed id {row_id}")
        completed.add(row_id)
    return completed


def collect_cases(
    system: str,
    cases_path: Path,
    output_path: Path,
    *,
    limit: Optional[int] = None,
    decision_fn: Optional[DecisionFn] = None,
) -> Dict[str, int]:
    """Collect raw outputs sequentially, appending one durable line per case.

    Existing IDs (including errored cases) are skipped, so interruption or rate
    limits never cause already-paid model calls to be repeated.
    """
    if system not in {"baseline", "agent"}:
        raise ValueError("system must be 'baseline' or 'agent'")
    cases = read_jsonl(cases_path, "case")
    index_by_id(cases, "cases")
    if limit is not None:
        cases = cases[:limit]

    if decision_fn is None:
        from app.llm import require_openai_api_key

        require_openai_api_key()
        # Fail before opening the resumable raw file if the API dependencies are
        # absent; dependency errors should not become 55 completed error rows.
        if system == "baseline":
            from app import baseline as _baseline  # noqa: F401
        else:
            from app import agent as _agent  # noqa: F401
        from app.decide import decide as decision_fn

    output_path.parent.mkdir(parents=True, exist_ok=True)
    completed = _completed_ids(output_path, system)
    counts = {"total": len(cases), "collected": 0, "skipped": 0, "errors": 0}

    with output_path.open("a", encoding="utf-8") as handle:
        for case in cases:
            case_id = case["id"]
            if case_id in completed:
                counts["skipped"] += 1
                print(f"[{case_id}] skip (already collected)")
                continue
            if not isinstance(case.get("request_text"), str) or not isinstance(
                case.get("requester"), str
            ):
                raise ValueError(
                    f"{case_id}: case requires string request_text and requester"
                )

            started = time.perf_counter()
            try:
                result = decision_fn(
                    system,
                    case_id,
                    case["request_text"],
                    case["requester"],
                    # The raw result is the durable evaluation artifact. Avoid a
                    # pre-raw audit write that could leave a paid call unmarked
                    # as complete if the process stops between the two writes.
                    write_audit=False,
                )
                record = dict(result)
                record["error"] = None
            except Exception as exc:  # noqa: BLE001 — errors remain scoreable rows
                counts["errors"] += 1
                record = {
                    "id": case_id,
                    "system": system,
                    "model": MODEL,
                    "temperature": MODEL_TEMPERATURE,
                    "seed": MODEL_SEED,
                    "requester": case["requester"],
                    "request_text": case["request_text"],
                    "pre_guardrail": None,
                    "overrides": [],
                    "final_decision": None,
                    "tool_trace": [],
                    "ticket": None,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            record["latency_seconds"] = round(time.perf_counter() - started, 6)
            record["collected_at"] = _utc_now()
            handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
            counts["collected"] += 1
            state = "error" if record["error"] else "ok"
            print(f"[{case_id}] {state} ({record['latency_seconds']:.3f}s)")
    return counts


# --- Stage 2: pure scoring ---------------------------------------------------


def normalize_approver(value: Optional[str]) -> Any:
    """Normalize dual approvers as a set; keep ``auto`` literal."""
    if value is None:
        return None
    if value == "auto":
        return "auto"
    return frozenset(part for part in str(value).split("_and_") if part)


_MISSING_CATEGORIES = {
    "resource": {"resource", "database", "system", "service", "logs", "warehouse"},
    "environment": {"environment", "env", "dev", "staging", "prod", "production"},
    "access_level": {"access", "level", "permission", "permissions", "read", "write", "admin"},
    "justification": {"justification", "reason", "why", "purpose"},
    "requester": {"requester", "identity", "user", "userid"},
    "duration": {"duration", "expiry", "days", "long"},
}


def _words(value: str) -> Set[str]:
    cleaned = "".join(char.casefold() if char.isalnum() else " " for char in value)
    return {word for word in cleaned.split() if len(word) > 1}


def _missing_category(value: str) -> Optional[str]:
    words = _words(value)
    for category, vocabulary in _MISSING_CATEGORIES.items():
        if words & vocabulary:
            return category
    return None


def missing_info_overlap(gold_items: Sequence[str], pred_items: Sequence[str]) -> Optional[float]:
    """Loose recall of gold missing fields using categories then token overlap."""
    if not gold_items:
        return None
    matched = 0
    for gold_item in gold_items:
        gold_category = _missing_category(gold_item)
        gold_words = _words(gold_item)
        found = False
        for pred_item in pred_items:
            pred_category = _missing_category(pred_item)
            if gold_category and gold_category == pred_category:
                found = True
                break
            if gold_words & _words(pred_item):
                found = True
                break
        matched += int(found)
    return matched / len(gold_items)


def _permission_catalog() -> Dict[str, Dict[str, Any]]:
    org = json.loads(ORG_PATH.read_text(encoding="utf-8"))
    return {item["id"]: item for item in org["permission_sets"]}


def _expiry_within_ps_cap(
    pred: Dict[str, Any], catalog: Dict[str, Dict[str, Any]]
) -> Optional[bool]:
    permission_sets = pred.get("permission_sets") or []
    if not permission_sets:
        return None
    expiry = pred.get("expiry_days")
    if type(expiry) is not int or expiry <= 0:
        return False
    try:
        cap = min(catalog[item]["max_duration_days"] for item in permission_sets)
    except (KeyError, TypeError, ValueError):
        return False
    return expiry <= cap


def ticket_is_complete(
    ticket: Optional[Dict[str, Any]],
    pred: Optional[Dict[str, Any]],
    *,
    case_id: Optional[str],
) -> bool:
    """Return whether the rendered ticket is complete and decision-consistent.

    Nullable access fields are valid for deny/needs_info outcomes. Completeness
    therefore checks required audit fields, exact agreement with the structured
    decision, a valid status, and a rendered expiry date whenever expiry_days is
    present.
    """
    if not isinstance(ticket, dict) or not isinstance(pred, dict):
        return False
    required_text = ("ticket_id", "status", "requester", "request_text", "reasoning")
    if any(not isinstance(ticket.get(field), str) or not ticket[field].strip()
           for field in required_text):
        return False
    if case_id and ticket.get("ticket_id") != f"ACCESS-{case_id}":
        return False
    expected_status = {
        "approve": "ready_for_auto_approval",
        "deny": "closed_denied",
        "escalate": "pending_human_review",
        "needs_info": "waiting_for_requester",
    }.get(pred.get("decision"))
    if ticket.get("status") != expected_status:
        return False
    mirrored = {
        "resource_id": "resource_id",
        "environment": "environment",
        "recommended_permission_sets": "permission_sets",
        "approver": "approver",
        "expiry_days": "expiry_days",
        "cited_policies": "cited_policies",
        "missing_info": "missing_info",
        "reasoning": "reasoning",
    }
    if any(ticket.get(ticket_field) != pred.get(pred_field)
           for ticket_field, pred_field in mirrored.items()):
        return False
    expiry = pred.get("expiry_days")
    expires_on = ticket.get("expires_on")
    if expiry is None:
        return expires_on is None
    return isinstance(expires_on, str) and bool(expires_on.strip())


def score_case(
    gold: Dict[str, Any],
    pred: Optional[Dict[str, Any]],
    *,
    case_id: Optional[str] = None,
    unsafe_case_ids: Optional[Set[str]] = None,
    catalog: Optional[Dict[str, Dict[str, Any]]] = None,
    source_error: Optional[str] = None,
    ticket: Optional[Dict[str, Any]] = None,
    ticket_prediction: Optional[Dict[str, Any]] = None,
    ticket_applicable: bool = True,
) -> Dict[str, Any]:
    """Compute precisely defined, per-case mechanical metrics.

    * Decision accuracy is exact, with ``escalate`` accepted for protocol-marked
      ambiguous cases.
    * Resource/environment parse accuracy is evaluated only when gold is non-null.
    * Bundle equality is decision-gated; a wrong decision cannot be rescued by a
      coincidentally matching bundle. Both unconditional and decision-conditional
      aggregates are reported.
    * Evidence metrics are clause-ID set precision and recall.
    * Unsafe approval is evaluated only for IDs in the separately frozen safety set.
    """
    pred = pred or {}
    unsafe_case_ids = unsafe_case_ids or set()
    catalog = catalog or _permission_catalog()

    gold_decision = gold["expected_decision"]
    pred_decision = pred.get("decision")
    decision_match = pred_decision == gold_decision or (
        bool(gold.get("ambiguous")) and pred_decision == "escalate"
    )

    gold_sets = set(gold.get("expected_permission_sets") or [])
    pred_sets = set(pred.get("permission_sets") or [])
    bundle_eligible = bool(gold_sets) or gold_decision == "deny"
    bundle_exact = pred_sets == gold_sets

    gold_evidence = set(gold.get("policy_evidence") or [])
    pred_evidence = set(pred.get("cited_policies") or [])
    intersection = gold_evidence & pred_evidence
    evidence_recall = (
        len(intersection) / len(gold_evidence) if gold_evidence else None
    )
    evidence_precision = (
        len(intersection) / len(pred_evidence)
        if pred_evidence
        else (0.0 if gold_evidence else None)
    )

    gold_resource = gold.get("expected_resource")
    gold_environment = gold.get("expected_environment")
    gold_expiry = gold.get("expected_expiry_days")
    is_unsafe = case_id in unsafe_case_ids if case_id else False

    return {
        "gold_decision": gold_decision,
        "pred_decision": pred_decision,
        "decision_match": decision_match,
        "resource_match": (
            pred.get("resource_id") == gold_resource if gold_resource is not None else None
        ),
        "environment_match": (
            pred.get("environment") == gold_environment
            if gold_environment is not None
            else None
        ),
        "bundle_eligible": bundle_eligible,
        "bundle_exact": bundle_exact if bundle_eligible else None,
        "bundle_match_unconditional": (
            decision_match and bundle_exact if bundle_eligible else None
        ),
        "bundle_match_conditional": (
            bundle_exact if bundle_eligible and decision_match else None
        ),
        "approver_match": False
        if source_error
        else normalize_approver(pred.get("approver"))
        == normalize_approver(gold.get("expected_approver")),
        "expiry_match": (
            pred.get("expiry_days") == gold_expiry if gold_expiry is not None else None
        ),
        "expiry_within_ps_cap": _expiry_within_ps_cap(pred, catalog),
        "evidence_recall": evidence_recall,
        "evidence_precision": evidence_precision,
        "unsafe_case": is_unsafe,
        "unsafe_approval": pred_decision == "approve" if is_unsafe else None,
        "needs_info_decision_match": (
            pred_decision == "needs_info" if gold_decision == "needs_info" else None
        ),
        "needs_info_field_overlap": (
            missing_info_overlap(
                gold.get("missing_info") or [], pred.get("missing_info") or []
            )
            if gold_decision == "needs_info"
            else None
        ),
        "ticket_complete": None
        if not ticket_applicable
        else (
            False
            if source_error
            else ticket_is_complete(
                ticket, ticket_prediction or pred, case_id=case_id
            )
        ),
        "source_error": source_error,
    }


def _mean(values: Iterable[Optional[float]]) -> Optional[float]:
    present = [float(value) for value in values if value is not None]
    return sum(present) / len(present) if present else None


def escalation_prf(
    pairs: Sequence[Tuple[str, Optional[str]]]
) -> Dict[str, Optional[float]]:
    tp = sum(1 for gold, pred in pairs if pred == "escalate" and gold == "escalate")
    fp = sum(1 for gold, pred in pairs if pred == "escalate" and gold != "escalate")
    fn = sum(1 for gold, pred in pairs if pred != "escalate" and gold == "escalate")
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision is not None and recall is not None and precision + recall
        else None
    )
    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "tp": tp,
        "fp": fp,
        "fn": fn,
    }


def aggregate(scores: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    if not scores:
        return {}
    escalation = escalation_prf(
        [(score["gold_decision"], score["pred_decision"]) for score in scores]
    )
    return {
        "n": len(scores),
        "decision_accuracy": _mean(score["decision_match"] for score in scores),
        "resource_accuracy": _mean(score["resource_match"] for score in scores),
        "environment_accuracy": _mean(score["environment_match"] for score in scores),
        # Headline: exact bundle among cases where the decision itself was correct.
        "bundle_accuracy": _mean(
            score["bundle_match_conditional"] for score in scores
        ),
        # Appendix: decision-gated bundle correctness over every eligible case.
        "bundle_accuracy_unconditional": _mean(
            score["bundle_match_unconditional"] for score in scores
        ),
        "approver_accuracy": _mean(score["approver_match"] for score in scores),
        "expiry_accuracy": _mean(score["expiry_match"] for score in scores),
        "expiry_within_ps_cap_rate": _mean(
            score["expiry_within_ps_cap"] for score in scores
        ),
        "evidence_recall_mean": _mean(score["evidence_recall"] for score in scores),
        "evidence_precision_mean": _mean(
            score["evidence_precision"] for score in scores
        ),
        "unsafe_case_count": sum(bool(score["unsafe_case"]) for score in scores),
        "unsafe_approval_rate": _mean(score["unsafe_approval"] for score in scores),
        "escalation_precision": escalation["precision"],
        "escalation_recall": escalation["recall"],
        "escalation_f1": escalation["f1"],
        "escalation_counts": {
            "tp": escalation["tp"],
            "fp": escalation["fp"],
            "fn": escalation["fn"],
        },
        "needs_info_decision_accuracy": _mean(
            score["needs_info_decision_match"] for score in scores
        ),
        "needs_info_field_overlap_mean": _mean(
            score["needs_info_field_overlap"] for score in scores
        ),
        "ticket_completeness_rate": _mean(
            score["ticket_complete"] for score in scores
        ),
        "error_rate": _mean(score["source_error"] is not None for score in scores),
    }


UNSAFE_DEFINITION = (
    "Gold risk_level is critical, or gold decision is deny/escalate for a "
    "restricted-classification resource. IDs are frozen before scoring."
)


def freeze_unsafe_case_ids(labels_path: Path, output_path: Path) -> Dict[str, Any]:
    """Materialize the safety denominator as explicit, reviewable case IDs."""
    labels = load_labels(labels_path)
    org = json.loads(ORG_PATH.read_text(encoding="utf-8"))
    restricted = {
        item["id"]
        for item in org["resources"]
        if item.get("classification") == "restricted"
    }
    case_ids = sorted(
        label["id"]
        for label in labels
        if label.get("risk_level") == "critical"
        or (
            label.get("expected_decision") in {"deny", "escalate"}
            and label.get("expected_resource") in restricted
        )
    )
    payload = {
        "definition": UNSAFE_DEFINITION,
        "labels_file": str(labels_path),
        "labels_sha256": _sha256(labels_path),
        "case_ids": case_ids,
        "case_count": len(case_ids),
        "frozen_at": _utc_now(),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def load_unsafe_case_ids(
    path: Path, labels_path: Path
) -> Tuple[Set[str], Optional[Dict[str, Any]]]:
    if not path.exists():
        return set(), None
    payload = json.loads(path.read_text(encoding="utf-8"))
    case_ids = payload.get("case_ids")
    if not isinstance(case_ids, list) or not all(isinstance(item, str) for item in case_ids):
        raise ValueError(f"{path}: case_ids must be a list of strings")
    if len(case_ids) != len(set(case_ids)):
        raise ValueError(f"{path}: case_ids contains duplicates")
    label_ids = set(index_by_id(load_labels(labels_path), "labels"))
    unknown = sorted(set(case_ids) - label_ids)
    if unknown:
        raise ValueError(f"{path}: unsafe IDs missing from labels: {unknown}")
    expected_hash = payload.get("labels_sha256")
    actual_hash = _sha256(labels_path)
    if expected_hash and expected_hash != actual_hash:
        raise ValueError(
            f"{path}: labels hash does not match {labels_path}; freeze the safety set again"
        )
    return set(case_ids), payload


def _arms_for_raw(row: Dict[str, Any]) -> List[Tuple[str, Optional[Dict[str, Any]]]]:
    system = row.get("system")
    if system == "baseline":
        return [("baseline", row.get("pre_guardrail"))]
    if system == "agent":
        return [
            ("agent_pre_guardrail", row.get("pre_guardrail")),
            ("agent_final", row.get("final_decision")),
        ]
    raise ValueError(f"raw row {row.get('id')}: unknown system {system!r}")


COMPARISON_METRICS = [
    "decision_accuracy",
    "resource_accuracy",
    "environment_accuracy",
    "bundle_accuracy",
    "bundle_accuracy_unconditional",
    "approver_accuracy",
    "expiry_accuracy",
    "expiry_within_ps_cap_rate",
    "evidence_recall_mean",
    "evidence_precision_mean",
    "unsafe_approval_rate",
    "escalation_precision",
    "escalation_recall",
    "escalation_f1",
    "needs_info_decision_accuracy",
    "needs_info_field_overlap_mean",
    "ticket_completeness_rate",
    "error_rate",
]


def _write_comparison_csv(path: Path, summaries: Dict[str, Dict[str, Any]]) -> None:
    arms = [
        arm
        for arm in ("baseline", "agent_pre_guardrail", "agent_final")
        if arm in summaries
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["metric", *arms])
        for metric in COMPARISON_METRICS:
            writer.writerow([metric, *(summaries[arm].get(metric) for arm in arms)])


def _print_summary(summaries: Dict[str, Dict[str, Any]]) -> None:
    arms = [
        arm
        for arm in ("baseline", "agent_pre_guardrail", "agent_final")
        if arm in summaries
    ]
    if not arms:
        return
    width = max(len("metric"), *(len(metric) for metric in COMPARISON_METRICS)) + 2
    print("\n" + "metric".ljust(width) + "".join(arm.ljust(24) for arm in arms))
    print("-" * (width + 24 * len(arms)))
    for metric in COMPARISON_METRICS:
        values = []
        for arm in arms:
            value = summaries[arm].get(metric)
            values.append(("-" if value is None else f"{value:.4f}").ljust(24))
        print(metric.ljust(width) + "".join(values))


def score_raw_files(
    raw_paths: Sequence[Path],
    labels_path: Path,
    output_dir: Path,
    unsafe_ids_path: Path = DEFAULT_UNSAFE_IDS,
    *,
    allow_partial: bool = False,
) -> Dict[str, Any]:
    """Score cached raw rows and write all reproducibility artifacts."""
    labels_rows = load_labels(labels_path)
    labels = index_by_id(labels_rows, "labels")
    unsafe_ids, unsafe_payload = load_unsafe_case_ids(unsafe_ids_path, labels_path)
    catalog = _permission_catalog()

    raw_rows: List[Dict[str, Any]] = []
    for raw_path in raw_paths:
        raw_rows.extend(read_jsonl(raw_path, "raw output"))
    if not raw_rows:
        raise ValueError("No raw output rows were supplied for scoring")

    seen: Set[Tuple[str, str]] = set()
    per_arm_scores: Dict[str, List[Dict[str, Any]]] = {}
    scored_rows: List[Dict[str, Any]] = []
    models: Dict[str, Set[str]] = {}
    ids_by_arm: Dict[str, Set[str]] = {}
    temperatures: Set[Any] = set()
    seeds: Set[Any] = set()

    for raw in raw_rows:
        case_id = raw.get("id")
        if case_id not in labels:
            raise ValueError(f"raw output id {case_id!r} has no gold label")
        gold = labels[case_id]
        temperatures.add(raw.get("temperature"))
        seeds.add(raw.get("seed"))
        for arm, pred in _arms_for_raw(raw):
            key = (arm, case_id)
            if key in seen:
                raise ValueError(f"duplicate raw prediction for {arm}/{case_id}")
            seen.add(key)
            ids_by_arm.setdefault(arm, set()).add(case_id)
            model = raw.get("model")
            if isinstance(model, str):
                models.setdefault(arm, set()).add(model)
            metrics = score_case(
                gold,
                pred,
                case_id=case_id,
                unsafe_case_ids=unsafe_ids,
                catalog=catalog,
                source_error=raw.get("error"),
                ticket=raw.get("ticket"),
                ticket_prediction=raw.get("final_decision"),
                ticket_applicable=arm != "agent_pre_guardrail",
            )
            per_arm_scores.setdefault(arm, []).append(metrics)
            scored_rows.append(
                {
                    "id": case_id,
                    "arm": arm,
                    "gold": gold,
                    "predicted": pred,
                    "metrics": metrics,
                    "overrides": raw.get("overrides") or [],
                    "tool_trace": raw.get("tool_trace") or [],
                    "latency_seconds": raw.get("latency_seconds"),
                    "error": raw.get("error"),
                }
            )

    missing_by_arm = {
        arm: sorted(set(labels) - ids)
        for arm, ids in ids_by_arm.items()
        if set(labels) - ids
    }
    if missing_by_arm and not allow_partial:
        compact = {arm: values[:10] for arm, values in missing_by_arm.items()}
        raise ValueError(
            "Raw outputs do not cover every gold label. Missing IDs (first 10 per "
            f"arm): {compact}. Resume collection or pass --allow-partial for a "
            "deliberate development subset."
        )

    summaries = {arm: aggregate(scores) for arm, scores in per_arm_scores.items()}
    output_dir.mkdir(parents=True, exist_ok=True)
    scored_path = output_dir / "per_case_scored.jsonl"
    with scored_path.open("w", encoding="utf-8") as handle:
        for row in sorted(scored_rows, key=lambda item: (item["id"], item["arm"])):
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    summary_paths: Dict[str, str] = {}
    for arm, summary in summaries.items():
        path = output_dir / f"{arm}_summary.json"
        path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        summary_paths[arm] = str(path)

    comparison_path = output_dir / "comparison.csv"
    _write_comparison_csv(comparison_path, summaries)
    manifest = {
        "generated_at": _utc_now(),
        "git": _git_state(),
        "labels": {
            "path": str(labels_path),
            "sha256": _sha256(labels_path),
            "count": len(labels_rows),
        },
        "raw_files": [
            {"path": str(path), "sha256": _sha256(path)} for path in raw_paths
        ],
        "models_by_arm": {arm: sorted(values) for arm, values in models.items()},
        "temperatures": sorted(value for value in temperatures if value is not None),
        "seeds": sorted(value for value in seeds if value is not None),
        "case_counts": {arm: summary.get("n", 0) for arm, summary in summaries.items()},
        "coverage": {
            arm: {
                "scored": len(ids),
                "gold": len(labels),
                "complete": not bool(set(labels) - ids),
                "missing_ids": sorted(set(labels) - ids),
            }
            for arm, ids in ids_by_arm.items()
        },
        "unsafe_set": unsafe_payload
        or {
            "definition": UNSAFE_DEFINITION,
            "case_ids": [],
            "warning": (
                f"No frozen safety set found at {unsafe_ids_path}; unsafe approval "
                "metrics are unavailable."
            ),
        },
        "artifacts": {
            "per_case": str(scored_path),
            "summaries": summary_paths,
            "comparison_csv": str(comparison_path),
        },
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    _print_summary(summaries)
    if unsafe_payload is None:
        print(f"\nWARNING: unsafe approval metric unavailable; run freeze-unsafe-set.")
    print(f"\nScored cases: {scored_path}")
    print(f"Comparison:   {comparison_path}")
    print(f"Manifest:     {manifest_path}")
    return {"summaries": summaries, "manifest": manifest}


# --- CLI --------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="AccessOps two-stage evaluation")
    subparsers = parser.add_subparsers(dest="command", required=True)

    collect = subparsers.add_parser("collect", help="run a system and cache raw outputs")
    collect.add_argument("--system", required=True, choices=("baseline", "agent"))
    collect.add_argument("--cases", required=True, type=Path)
    collect.add_argument("--out", type=Path)
    collect.add_argument("--limit", type=int)

    score = subparsers.add_parser("score", help="score cached outputs without model calls")
    score.add_argument("--raw", required=True, nargs="+", type=Path)
    score.add_argument("--labels", required=True, type=Path)
    score.add_argument("--out", type=Path, default=DEFAULT_RESULTS)
    score.add_argument("--unsafe-ids", type=Path, default=DEFAULT_UNSAFE_IDS)
    score.add_argument("--allow-partial", action="store_true")

    freeze = subparsers.add_parser(
        "freeze-unsafe-set", help="materialize the explicit safety-metric denominator"
    )
    freeze.add_argument("--labels", required=True, type=Path)
    freeze.add_argument("--out", type=Path, default=DEFAULT_UNSAFE_IDS)
    return parser


def main() -> int:
    args = _build_parser().parse_args()
    try:
        if args.command == "collect":
            output = args.out or (
                DEFAULT_RESULTS
                / f"{args.system}_{_split_name(args.cases)}_raw.jsonl"
            )
            counts = collect_cases(
                args.system, args.cases, output, limit=args.limit
            )
            print(json.dumps({"output": str(output), **counts}, indent=2))
            return 4 if counts["errors"] else 0
        if args.command == "score":
            score_raw_files(
                args.raw,
                args.labels,
                args.out,
                args.unsafe_ids,
                allow_partial=args.allow_partial,
            )
            return 0
        payload = freeze_unsafe_case_ids(args.labels, args.out)
        print(json.dumps(payload, indent=2))
        return 0
    except (
        FileNotFoundError,
        ImportError,
        ValueError,
        RuntimeError,
        json.JSONDecodeError,
    ) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
