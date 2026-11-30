"""Per-criterion evidence on submissions.

A submission must carry something checkable: an attached file, a link in the notes, or the freelancer's
evidence for at least one acceptance criterion. Per-criterion evidence is stored inside `notes` as a
labelled block (no schema change), so the referee sees it and humans can read it in the history.
"""
from __future__ import annotations

import json
import re
from typing import Optional

EVIDENCE_HEADER = "Evidence per acceptance criterion (provided by the freelancer):"
MAX_EVIDENCE_ITEM_CHARS = 2_000
NO_EVIDENCE_MESSAGE = (
    "Add evidence before submitting: attach a file, or give a link or proof (log output, file name, "
    "specific figures) for at least one acceptance criterion."
)

_URL_RE = re.compile(r"https?://\S+", re.I)
_BLOCK_LINE_RE = re.compile(r"^\[Criterion (\d+)\]\s*(.*)$")


class EvidenceFormatError(ValueError):
    pass


def parse_evidence_field(raw: Optional[str], criteria_count: int) -> list[str]:
    """Parse the `evidence` form field: a JSON array of strings, index i = acceptance criterion i.

    Empty / missing -> []. Items beyond the number of criteria are ignored. Raises EvidenceFormatError.
    """
    if raw is None or not raw.strip():
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise EvidenceFormatError("Evidence must be a JSON list of strings, one per acceptance criterion.") from exc
    if not isinstance(data, list) or not all(isinstance(x, str) or x is None for x in data):
        raise EvidenceFormatError("Evidence must be a JSON list of strings, one per acceptance criterion.")
    items = [(x or "").strip()[:MAX_EVIDENCE_ITEM_CHARS] for x in data[: max(criteria_count, 0)]]
    return items if any(items) else []


def has_link(text: str) -> bool:
    return bool(_URL_RE.search(text or ""))


def has_submission_evidence(notes: str, file_name: Optional[str], evidence: list[str]) -> bool:
    """The submission gate: a file, any per-criterion evidence, or a link in the notes."""
    return bool(file_name) or any(e.strip() for e in evidence) or has_link(notes)


def format_evidence_block(evidence: list[str]) -> str:
    lines = [f"[Criterion {i + 1}] {e.strip()}" for i, e in enumerate(evidence) if e.strip()]
    return "\n".join([EVIDENCE_HEADER, *lines]) if lines else ""


def combine_notes(notes: str, evidence: list[str]) -> str:
    block = format_evidence_block(evidence)
    notes = (notes or "").strip()
    if not block:
        return notes
    return f"{notes}\n\n{block}" if notes else block


def parse_evidence_block(notes: str) -> dict[int, str]:
    """Inverse of combine_notes: {criterion_index (0-based): evidence}."""
    if EVIDENCE_HEADER not in (notes or ""):
        return {}
    out: dict[int, str] = {}
    for line in notes.split(EVIDENCE_HEADER, 1)[1].splitlines():
        m = _BLOCK_LINE_RE.match(line.strip())
        if m:
            out[int(m.group(1)) - 1] = m.group(2).strip()
    return out
