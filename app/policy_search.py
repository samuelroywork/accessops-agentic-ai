"""Clause-level policy retrieval with Chroma and deterministic fallback backends."""

import argparse
import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import CHROMA_INDEX_DIR, POLICIES_DIR


PolicyChunk = Dict[str, Any]
CLAUSE_HEADING = re.compile(r"^##\s+(§\d+\.\d+)\s+(.+?)\s*$", re.MULTILINE)
TOKEN = re.compile(r"[a-z0-9]+")
EXPECTED_CLAUSE_COUNT = 40
COLLECTION_NAME = "accessops_policy_clauses"


def parse_policy_chunks(
    policy_dir: Path = POLICIES_DIR,
    expected_count: Optional[int] = EXPECTED_CLAUSE_COUNT,
) -> List[PolicyChunk]:
    """Parse Markdown policies into one complete chunk per ``## §X.Y`` clause."""
    chunks: List[PolicyChunk] = []
    for policy_file in sorted(Path(policy_dir).glob("POL-*.md")):
        policy_id = policy_file.name.split("_")[0]
        text = policy_file.read_text()
        headings = list(CLAUSE_HEADING.finditer(text))
        for index, heading in enumerate(headings):
            body_start = heading.end()
            body_end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
            section = heading.group(1)
            title = heading.group(2).strip()
            body = text[body_start:body_end].strip()
            chunks.append(
                {
                    "clause_id": f"{policy_id} {section}",
                    "policy": policy_id,
                    "title": title,
                    "text": body,
                }
            )

    clause_ids = [chunk["clause_id"] for chunk in chunks]
    if len(clause_ids) != len(set(clause_ids)):
        duplicates = sorted(
            clause_id for clause_id, count in Counter(clause_ids).items() if count > 1
        )
        raise ValueError(f"Duplicate policy clause IDs: {duplicates}")
    if expected_count is not None and len(chunks) != expected_count:
        raise ValueError(f"Expected {expected_count} policy clauses, parsed {len(chunks)}")
    return chunks


def _tokens(text: str) -> List[str]:
    normalized = []
    for token in TOKEN.findall(text.casefold()):
        if len(token) > 4 and token.endswith("ies"):
            token = token[:-3] + "y"
        elif len(token) > 4 and token.endswith("s") and not token.endswith("ss"):
            token = token[:-1]
        normalized.append(token)
    return normalized


def _fallback_search(query: str, k: int) -> List[PolicyChunk]:
    chunks = parse_policy_chunks()
    token_counts = [
        Counter(_tokens(f"{chunk['policy']} {chunk['title']} {chunk['text']}"))
        for chunk in chunks
    ]
    document_frequency = Counter()
    for counts in token_counts:
        document_frequency.update(counts.keys())

    query_counts = Counter(_tokens(query))
    if not query_counts:
        return []
    document_count = len(chunks)
    query_weight = 0.0
    idf = {}
    for token, count in query_counts.items():
        weight = math.log((document_count + 1) / (document_frequency[token] + 1)) + 1.0
        idf[token] = weight
        query_weight += weight * count

    ranked = []
    for chunk, counts in zip(chunks, token_counts):
        raw_score = 0.0
        matched_terms = 0
        for token, query_count in query_counts.items():
            term_frequency = counts[token]
            if term_frequency:
                matched_terms += 1
                raw_score += idf[token] * query_count * (1.0 + math.log(term_frequency))
        if raw_score <= 0:
            continue
        coverage = matched_terms / len(query_counts)
        score = (raw_score / query_weight) * (0.5 + 0.5 * coverage)
        ranked.append((score, chunk))

    ranked.sort(key=lambda item: (-item[0], item[1]["clause_id"]))
    return [
        {**chunk, "score": round(score, 6), "backend": "idf_overlap"}
        for score, chunk in ranked[:k]
    ]


def _chroma_collection(create: bool = False) -> Any:
    try:
        import chromadb
    except ImportError as exc:
        raise RuntimeError(
            "Chroma is not installed. Install chromadb or use backend='fallback'."
        ) from exc

    if create:
        CHROMA_INDEX_DIR.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(CHROMA_INDEX_DIR))
    return client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )


def build_index() -> Dict[str, Any]:
    """Idempotently upsert all policy clauses into the persistent Chroma index."""
    chunks = parse_policy_chunks()
    collection = _chroma_collection(create=True)
    current = collection.get()
    current_ids = set(current.get("ids", []))
    desired_ids = {chunk["clause_id"] for chunk in chunks}
    stale_ids = sorted(current_ids - desired_ids)
    if stale_ids:
        collection.delete(ids=stale_ids)

    collection.upsert(
        ids=[chunk["clause_id"] for chunk in chunks],
        documents=[f"{chunk['title']}\n{chunk['text']}" for chunk in chunks],
        metadatas=[
            {
                "clause_id": chunk["clause_id"],
                "policy": chunk["policy"],
                "title": chunk["title"],
            }
            for chunk in chunks
        ],
    )
    return {
        "backend": "chroma",
        "collection": COLLECTION_NAME,
        "clauses": len(chunks),
        "index_dir": str(CHROMA_INDEX_DIR),
        "removed_stale": stale_ids,
    }


def _chroma_search(query: str, k: int) -> List[PolicyChunk]:
    collection = _chroma_collection(create=False)
    count = collection.count()
    if count == 0:
        raise RuntimeError("Chroma policy collection is empty; run build_index() first")
    result = collection.query(
        query_texts=[query],
        n_results=min(k, count),
        include=["documents", "metadatas", "distances"],
    )
    documents = result["documents"][0]
    metadatas = result["metadatas"][0]
    distances = result["distances"][0]
    hits = []
    for document, metadata, distance in zip(documents, metadatas, distances):
        hits.append(
            {
                "clause_id": metadata["clause_id"],
                "policy": metadata["policy"],
                "title": metadata["title"],
                "text": document.split("\n", 1)[1] if "\n" in document else document,
                "score": round(1.0 / (1.0 + max(float(distance), 0.0)), 6),
                "backend": "chroma",
            }
        )
    return hits


def search_policies(query: str, k: int = 5, backend: str = "auto") -> List[PolicyChunk]:
    """Search policies by concepts, not by pasting an entire access request.

    Agents should issue multiple short searches such as ``contractor production
    access`` and ``self approval``. With only 40 clauses, query phrasing is the
    main retrieval risk. ``backend='fallback'`` is deterministic and dependency-free;
    ``backend='chroma'`` uses the persistent semantic index.
    """
    if not isinstance(query, str) or not query.strip():
        return []
    if not isinstance(k, int) or isinstance(k, bool) or k <= 0:
        raise ValueError("k must be a positive integer")
    if backend == "fallback":
        return _fallback_search(query, k)
    if backend == "chroma":
        return _chroma_search(query, k)
    if backend != "auto":
        raise ValueError("backend must be 'auto', 'chroma', or 'fallback'")

    if CHROMA_INDEX_DIR.exists():
        try:
            return _chroma_search(query, k)
        except RuntimeError:
            pass
    return _fallback_search(query, k)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the AccessOps Chroma policy index")
    parser.add_argument(
        "--fallback-query",
        help="Run a dependency-free retrieval query instead of building Chroma",
    )
    parser.add_argument("--k", type=int, default=5)
    args = parser.parse_args()
    if args.fallback_query:
        print(
            json.dumps(
                search_policies(args.fallback_query, k=args.k, backend="fallback"),
                indent=2,
            )
        )
        return 0
    try:
        print(json.dumps(build_index(), indent=2))
    except RuntimeError as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
