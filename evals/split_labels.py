"""Freeze reconciled labels into deterministic, stratified dev/test files."""

import argparse
import hashlib
import json
import random
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, DefaultDict, Dict, List, Sequence, Tuple


ACCESSOPS_DIR = Path(__file__).resolve().parent.parent
if str(ACCESSOPS_DIR) not in sys.path:
    sys.path.insert(0, str(ACCESSOPS_DIR))

from evals.run_eval import index_by_id, read_jsonl  # noqa: E402


DEFAULT_SEED = 20260721


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stratified_split(
    rows: Sequence[Dict[str, Any]], test_size: int, seed: int
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Return dev/test rows with proportional allocation by gold decision."""
    if not 0 < test_size < len(rows):
        raise ValueError("test_size must be greater than zero and smaller than the dataset")
    groups: DefaultDict[str, List[Dict[str, Any]]] = defaultdict(list)
    for row in rows:
        decision = row.get("expected_decision")
        if not isinstance(decision, str):
            raise ValueError(f"{row.get('id')}: missing expected_decision")
        groups[decision].append(dict(row))

    rng = random.Random(seed)
    for group in groups.values():
        rng.shuffle(group)

    total = len(rows)
    quotas = {
        decision: test_size * len(group) / total for decision, group in groups.items()
    }
    allocations = {decision: int(quota) for decision, quota in quotas.items()}
    remaining = test_size - sum(allocations.values())
    order = sorted(
        groups,
        key=lambda decision: (
            -(quotas[decision] - allocations[decision]),
            decision,
        ),
    )
    for decision in order[:remaining]:
        allocations[decision] += 1

    test: List[Dict[str, Any]] = []
    dev: List[Dict[str, Any]] = []
    for decision, group in sorted(groups.items()):
        cut = allocations[decision]
        test.extend(group[:cut])
        dev.extend(group[cut:])
    rng.shuffle(test)
    rng.shuffle(dev)
    return dev, test


def _write_jsonl(path: Path, rows: Sequence[Dict[str, Any]]) -> None:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def freeze_split(
    labels_path: Path,
    dev_path: Path,
    test_path: Path,
    manifest_path: Path,
    *,
    test_size: int,
    seed: int = DEFAULT_SEED,
    force: bool = False,
) -> Dict[str, Any]:
    targets = (dev_path, test_path, manifest_path)
    existing = [str(path) for path in targets if path.exists()]
    if existing and not force:
        raise FileExistsError(
            f"Refusing to overwrite frozen split files: {existing}. Pass --force only "
            "when deliberately replacing a pre-evaluation split."
        )
    rows = read_jsonl(labels_path, "labels")
    index_by_id(rows, "labels")
    dev, test = stratified_split(rows, test_size, seed)
    dev_path.parent.mkdir(parents=True, exist_ok=True)
    test_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    _write_jsonl(dev_path, dev)
    _write_jsonl(test_path, test)
    payload = {
        "source": str(labels_path),
        "source_sha256": _sha256(labels_path),
        "seed": seed,
        "total": len(rows),
        "dev": {
            "path": str(dev_path),
            "count": len(dev),
            "sha256": _sha256(dev_path),
            "decisions": dict(Counter(row["expected_decision"] for row in dev)),
        },
        "test": {
            "path": str(test_path),
            "count": len(test),
            "sha256": _sha256(test_path),
            "decisions": dict(Counter(row["expected_decision"] for row in test)),
        },
        "frozen_at": datetime.now(timezone.utc).isoformat(),
    }
    manifest_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Freeze stratified AccessOps eval splits")
    parser.add_argument("--labels", required=True, type=Path)
    parser.add_argument("--dev", type=Path, default=ACCESSOPS_DIR / "evals" / "dev_set.jsonl")
    parser.add_argument("--test", type=Path, default=ACCESSOPS_DIR / "evals" / "test_set.jsonl")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=ACCESSOPS_DIR / "evals" / "split_manifest.json",
    )
    parser.add_argument("--test-size", type=int, default=20)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    try:
        result = freeze_split(
            args.labels,
            args.dev,
            args.test,
            args.manifest,
            test_size=args.test_size,
            seed=args.seed,
            force=args.force,
        )
        print(json.dumps(result, indent=2))
        return 0
    except (FileExistsError, FileNotFoundError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
