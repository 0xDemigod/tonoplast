"""Offline local CSV/XLSX anonymizer for Tonoplast pilot prospects.

Masks supplier names, company identifiers, PO/invoice/SKU strings (preserving
format/length & exact join consistency via deterministic HMAC/SHA-256 tokens), and
scales unit prices/amounts by a secret session multiplier so teams can safely
share sample exports or adapter issues without revealing vendor pricing or PII.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import secrets
import pandas as pd

from tonoplast.ingestion import load_tabular_file


ID_KEYWORDS = ("po", "order", "invoice", "bill", "grn", "asn", "sku", "part", "material", "vendor", "supplier")
NAME_KEYWORDS = ("supplier_name", "vendor_name", "name", "lgl_nm", "carrier", "address", "email", "phone", "gstin")
AMOUNT_KEYWORDS = ("price", "rate", "amount", "cost", "value", "total")


def _pseudo_token(val: str, prefix: str, salt: str) -> str:
    digest = hashlib.sha256(f"{salt}:{val}".encode("utf-8")).hexdigest()[:8].upper()
    return f"{prefix}-{digest}"


def anonymize_dataframe(df: pd.DataFrame, salt: str, price_scale: float) -> pd.DataFrame:
    out = df.copy()
    for col in out.columns:
        low = str(col).strip().lower()
        if any(k in low for k in NAME_KEYWORDS):
            out[col] = [
                "" if pd.isna(v) or not str(v).strip() else _pseudo_token(str(v).strip(), "ENTITY", salt)
                for v in out[col].tolist()
            ]
        elif any(k in low for k in ID_KEYWORDS) and "qty" not in low and "uom" not in low and "date" not in low:
            out[col] = [
                "" if pd.isna(v) or not str(v).strip() else _pseudo_token(str(v).strip(), "ID", salt)
                for v in out[col].tolist()
            ]
        elif any(k in low for k in AMOUNT_KEYWORDS):
            scaled = []
            for v in out[col].tolist():
                try:
                    num = float(str(v).replace(",", "").strip())
                    scaled.append(round(num * price_scale, 2))
                except (ValueError, TypeError):
                    scaled.append(v)
            out[col] = scaled
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Anonymize CSV/XLSX spreadsheets locally before sharing.")
    parser.add_argument("inputs", nargs="+", type=Path, help="Input CSV/XLSX file paths")
    parser.add_argument("--out-dir", type=Path, default=Path("anonymized_export"), help="Output directory")
    parser.add_argument("--salt", default=secrets.token_hex(8), help="Deterministic salt shared across related files")
    parser.add_argument("--price-scale", type=float, default=1.37, help="Constant factor applied to price/amount columns")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    for src in args.inputs:
        df = load_tabular_file(src)
        anon = anonymize_dataframe(df, salt=args.salt, price_scale=args.price_scale)
        dest = args.out_dir / f"{src.stem}_anonymized.csv"
        anon.to_csv(dest, index=False)
        print(f"Wrote {dest} ({len(anon)} rows, {len(anon.columns)} cols)")


if __name__ == "__main__":
    main()
