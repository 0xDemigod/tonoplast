"""Keyed deterministic PII scrubbing helpers for ingestion tables."""

from __future__ import annotations

import hashlib
import hmac
import os
from typing import Any, List, Tuple

import pandas as pd

PII_HASH_PREFIX = "PII-"


def scrub_pii_columns(df: pd.DataFrame, columns: List[str], salt: str) -> pd.DataFrame:
    """Replace values in ``columns`` with a keyed, deterministic hash (``PII-<16 hex>``).

    Same input + salt always gives the same token, so joins and duplicate checks still work.
    Blank cells and already-hashed values are left as they are, so re-ingesting is idempotent.
    """
    if not salt:
        raise ValueError("PII scrubbing needs a secret salt (TONOPLAST_PII_SALT).")
    out = df.copy()
    key = salt.encode("utf-8")

    def _hash(v: Any) -> Any:
        if v is None or pd.isna(v):
            return v
        text = str(v).strip()
        if not text or text.startswith(PII_HASH_PREFIX):
            return v
        return PII_HASH_PREFIX + hmac.new(key, text.encode("utf-8"), hashlib.sha256).hexdigest()[:16]

    for col in columns:
        if col in out.columns:
            out[col] = out[col].map(_hash)
    return out


def _pii_scrub_config() -> Tuple[List[str], str]:
    """Columns from ``TONOPLAST_PII_COLUMNS`` (comma-separated canonical names) and ``TONOPLAST_PII_SALT``."""
    cols = [c.strip() for c in os.getenv("TONOPLAST_PII_COLUMNS", "").split(",") if c.strip()]
    return cols, os.getenv("TONOPLAST_PII_SALT", "")
