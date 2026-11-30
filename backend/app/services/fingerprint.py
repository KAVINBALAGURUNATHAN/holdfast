"""Content fingerprint for duplicate-contract detection.

The fingerprint is a sha256 of the extracted contract text after normalisation (Unicode NFKC, lowercase,
all whitespace collapsed to single spaces, stripped), so re-uploading the same contract is detected even if
line endings, indentation or letter case differ. Standard library only: the backfill script reuses it.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata

_WS = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    return _WS.sub(" ", unicodedata.normalize("NFKC", text or "").lower()).strip()


def content_hash(text: str) -> str:
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()
