"""External Benchmark A: City of Austin Commodity Purchase Orders (3ebq-e9iz).

Tests Tonoplast ingestion, YAML auto-mapping, international/US numeric parsing,
US MM/DD/YYYY date parsing, and real-world UOM synonym coverage on 324k+ public PO rows.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import time
import tempfile
import pandas as pd

from tonoplast.engine import TonoplastClient, reset_shared_clients
from tonoplast.engine.harmonizer import UOM_SYNONYM_MAP, normalize_uom_quantity
from tonoplast.ingestion import auto_map_columns, load_tabular_file, validate_and_prepare_table


DEFAULT_CSV = (
    Path(__file__).resolve().parent
    / "external_benchmarks"
    / "downloads"
    / "austin_po_detail_3ebq_e9iz.csv"
)


def run_benchmark(csv_path: Path = DEFAULT_CSV, include_duckdb_ingest: bool = True) -> dict:
    if not csv_path.exists():
        raise FileNotFoundError(f"Austin dataset not found at {csv_path}")

    t0 = time.perf_counter()
    raw_df = load_tabular_file(csv_path)
    t_load = time.perf_counter() - t0

    # 1. Measure zero-config YAML auto-mapping on untouched Austin headers
    mapped_auto, rename_map = auto_map_columns(raw_df, "PURCHASE_ORDER_LINES")
    unmapped_cols = [c for c in raw_df.columns if c not in rename_map]

    t1 = time.perf_counter()
    po_report = validate_and_prepare_table(
        raw_df,
        "PURCHASE_ORDER_LINES",
        date_format="MM/DD/YYYY",
    )
    clean_df = po_report.dataframe
    val_warnings = po_report.warnings
    t_validate = time.perf_counter() - t1

    # 3. Profile UOM resolution across all distinct UOM codes present
    uom_series = raw_df["UNIT_OF_MEASURE"].fillna("").astype(str).str.strip().str.upper()
    uom_counts = Counter(uom_series.tolist())
    ea_synonyms = {"EA", "EACH", "PCS", "PIECES", "NOS", "UNITS", "NO"}
    known_pass_through = {
        "KG", "G", "MT", "LTR", "ML", "MTR", "MM", "LB",
        "GAL", "QT", "FT", "YD", "LNFT", "CUYD", "CUFT", "SQFT", "SQYD",
        "DZN", "GROSS", "PAIR", "TH",
        "BOX", "BAG", "CRATE", "PACK", "PK", "PALLET", "CASE", "CTN", "PKT",
        "ROLL", "BTL", "DRUM", "CAN", "SACK", "PAIL", "KIT", "LOT", "CYL", "SHT", "TUBE", "REAM",
    }

    recognized_uoms: dict[str, int] = {}
    unrecognized_uoms: dict[str, int] = {}
    for code, count in uom_counts.items():
        if not code:
            continue
        canon = UOM_SYNONYM_MAP.get(code, code)
        if canon in ea_synonyms or canon in known_pass_through or normalize_uom_quantity(1.0, code, "EA") != 1.0:
            recognized_uoms[code] = count
        else:
            unrecognized_uoms[code] = count

    non_empty_uom_rows = sum(v for k, v in uom_counts.items() if k)
    recognized_uom_rows = sum(recognized_uoms.values())

    duckdb_ingest_s = None
    duckdb_po_rows = None
    if include_duckdb_ingest:
        with tempfile.TemporaryDirectory() as tmp:
            t2 = time.perf_counter()
            reset_shared_clients()
            client = TonoplastClient(data_dir=tmp, db_path=":memory:", demo_mode=False)
            client.connect()
            client.bootstrap_schema_and_data()
            try:
                # Build minimal ITEM_MASTER and SUPPLIER_MASTER for relational completeness
                items = (
                    raw_df[["COMMODITY", "COMMODITY_DESCRIPTION", "UNIT_OF_MEASURE"]]
                    .drop_duplicates(subset=["COMMODITY"])
                    .rename(
                        columns={
                            "COMMODITY": "internal_part_num",
                            "COMMODITY_DESCRIPTION": "part_description",
                            "UNIT_OF_MEASURE": "base_uom",
                        }
                    )
                )
                items["base_uom"] = items["base_uom"].replace("", "EA").fillna("EA")
                items_report = validate_and_prepare_table(items, "ITEM_MASTER")
                client.ingest_table("ITEM_MASTER", items_report.dataframe, persist_csv=False)
                client.ingest_table("PURCHASE_ORDER_LINES", clean_df, persist_csv=False)
                duckdb_po_rows = int(
                    client.conn.execute(
                        f"SELECT COUNT(*) FROM {client.schema}.PURCHASE_ORDER_LINES"
                    ).fetchone()[0]
                )
            finally:
                client.close()
                reset_shared_clients()
            duckdb_ingest_s = round(time.perf_counter() - t2, 3)

    return {
        "dataset": "City of Austin Commodity Purchase Orders (3ebq-e9iz)",
        "source_url": "https://data.austintexas.gov/d/3ebq-e9iz",
        "raw_rows": len(raw_df),
        "raw_columns": list(raw_df.columns),
        "distinct_pos": int(raw_df["PURCHASE_ORDER"].nunique()),
        "distinct_vendors": int(raw_df["VENDOR_CODE"].nunique()),
        "distinct_commodities": int(raw_df["COMMODITY"].nunique()),
        "load_csv_seconds": round(t_load, 3),
        "validate_seconds": round(t_validate, 3),
        "duckdb_ingest_seconds": duckdb_ingest_s,
        "duckdb_po_rows_loaded": duckdb_po_rows,
        "auto_map_rename_map": rename_map,
        "auto_map_matched_count": len(rename_map),
        "auto_map_unmapped_cols": unmapped_cols,
        "explicit_map_missing_required": po_report.missing_required,
        "explicit_map_warnings": val_warnings,
        "blank_uom_rows": int(uom_counts.get("", 0)),
        "non_empty_uom_rows": non_empty_uom_rows,
        "distinct_non_empty_uom_codes": len([k for k in uom_counts if k]),
        "recognized_uom_codes_count": len(recognized_uoms),
        "recognized_uom_row_coverage_pct": round(100.0 * recognized_uom_rows / max(1, non_empty_uom_rows), 2),
        "top_unrecognized_uoms": dict(sorted(unrecognized_uoms.items(), key=lambda x: -x[1])[:20]),
        "invalid_order_date_count": int((clean_df["order_date"].isna() | (clean_df["order_date"].astype(str) == "")).sum()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--skip-duckdb", action="store_true")
    args = parser.parse_args()
    result = run_benchmark(args.csv, include_duckdb_ingest=not args.skip_duckdb)
    print(json.dumps(result, indent=2))
