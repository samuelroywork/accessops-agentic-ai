"""Provider-neutral extraction of a flat, ordered Pydantic AI tool trace."""

import json
from typing import Any, Dict, List, Optional


def _json_safe(value: Any) -> Any:
    """Normalize provider message parts so audit JSONL cannot fail serialization."""
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _coerce_args(args: Any) -> Any:
    if isinstance(args, str):
        try:
            return json.loads(args)
        except (ValueError, TypeError):
            return args
    return _json_safe(args)


def extract_trace(messages: List[Any]) -> List[Dict[str, Any]]:
    """Pair every tool call with its return by ID, preserving call order.

    A model response may contain several parallel calls. They are appended as a
    flat ordered list and paired independently, rather than assuming one call per
    model turn.
    """
    trace: List[Dict[str, Any]] = []
    pending: Dict[Optional[str], Dict[str, Any]] = {}

    for message in messages:
        for part in getattr(message, "parts", []) or []:
            kind = type(part).__name__
            if kind == "ToolCallPart":
                entry = {
                    "tool": getattr(part, "tool_name", None),
                    "args": _coerce_args(getattr(part, "args", None)),
                    "result": None,
                }
                call_id = getattr(part, "tool_call_id", None)
                trace.append(entry)
                pending[call_id] = entry
            elif kind == "ToolReturnPart":
                call_id = getattr(part, "tool_call_id", None)
                entry = pending.get(call_id)
                if entry is not None:
                    entry["result"] = _json_safe(getattr(part, "content", None))
    return trace
