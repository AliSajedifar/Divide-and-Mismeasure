"""Local exact-byte binding for the external English lexical resource."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

STOPWORD_RESOURCE_SHA256 = "3aff0320ac7e3f29079f62a289e82948b843791ccec51471460909c61d8a299a"
STOPWORDS_ENV = "M2M_ADAPTER_STOPWORDS_FILE"


class StopwordResourceError(ValueError):
    """An operator-supplied lexical resource is missing or differs from the study input."""


def stopword_bytes() -> bytes:
    """Read and authenticate one resource snapshot. No search paths or downloads."""
    value = os.environ.get(STOPWORDS_ENV)
    if not value or not Path(value).is_absolute():
        raise StopwordResourceError(f"{STOPWORDS_ENV} must name an absolute path to the study's English stopword file")
    try:
        data = Path(value).read_bytes()
    except OSError as exc:
        raise StopwordResourceError(f"{STOPWORDS_ENV} could not read {value!r}: {exc}") from exc
    actual = hashlib.sha256(data).hexdigest()
    if actual != STOPWORD_RESOURCE_SHA256:
        raise StopwordResourceError(f"{STOPWORDS_ENV} SHA-256 mismatch: expected {STOPWORD_RESOURCE_SHA256}, observed {actual}")
    return data


def english_stopwords() -> frozenset[str]:
    return frozenset(line for line in stopword_bytes().decode("utf-8").splitlines() if line and not line.startswith("#"))


def stopword_identity() -> dict[str, str | int]:
    return {"bytes": len(stopword_bytes()), "sha256": STOPWORD_RESOURCE_SHA256}
