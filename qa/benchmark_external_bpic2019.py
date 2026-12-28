"""External Benchmark B: BPI Challenge 2019 Real Enterprise SAP P2P (5,000-item CC BY 4.0 sample).

Converts real timestamped SAP Procure-to-Pay event traces (Purchasing Document, Item,
Goods Receipts, Cancel Goods Receipts, Invoice Receipts, Cancel Invoice Receipts) into
Tonoplast's canonical PURCHASE_ORDER_LINES, ASN_LINES_RAW, and SUPPLIER_INVOICES tables
and evaluates vw_ap_three_way_reconciliation against the published BPIC19 control counts.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import time
import pandas as pd

from tonoplast.engine import TonoplastClient, reset_shared_clients
from tonoplast.ingestion import validate_and_prepare_table


DEFAULT_SAMPLE = (
    Path(__file__).resolve().parent
    / "external_benchmarks"
    / "downloads"
    / "p2p_match_audit"
    / "web"
    / "data"
    / "sample.json"
)


def _epoch_min_to_iso(epoch_min: int) -> str:
    return datetime.fromtimestamp(epoch_min * 60, tz=timezone.utc).strftime("%Y-%m-%d")


def run_benchmark(sample_path: Path = DEFAULT_SAMPLE) -> dict:
    if not sample_path.exists():
        raise FileNotFoundError(f"BPIC19 sample.json not found at {sample_path}")

    payload = json.loads(sample_path.read_text(encoding="utf-8"))
    acts = payload["activities"]
    cats = payload["categories"]
    items = payload["items"]

    # Map real BPIC19 activity indices by name
    act_idx = {name: i for i, name in enumerate(acts)}
    gr_id = act_idx["Record Goods Receipt"]
    cancel_gr_id = act_idx["Cancel Goods Receipt"]
    ir_id = act_idx["Record Invoice Receipt"]
    subseq_ir_id = act_idx["Record Subsequent Invoice"]
    cancel_ir_id = act_idx["Cancel Invoice Receipt"]
    clear_id = act_idx["Clear Invoice"]
    po_create_id = act_idx["Create Purchase Order Item"]

    po_rows = []
    asn_rows = []
    inv_rows = []
    item_rows = []

    three_way_cats = {"3-way match, invoice after GR", "3-way match, invoice before GR"}
    bpic_expected_exceeds = 0
    bpic_expected_cleared_no_gr = 0
    bpic_expected_invoiced_no_gr_uncleared = 0
    three_way_item_count = 0
    total_events = 0

    for item_id, cat_i, evs, full_ev_count in items:
        total_events += int(full_ev_count)
        cat_name = cats[cat_i]
        if cat_name not in three_way_cats:
            continue
        three_way_item_count += 1

        po_num, line_str = item_id.split("_", 1)
        line_num = int(line_str)
        sku = f"BPIC-MAT-{item_id}"

        n_gr = sum(1 for a, _, _ in evs if a == gr_id)
        n_cgr = sum(1 for a, _, _ in evs if a == cancel_gr_id)
        net_gr = max(0, n_gr - n_cgr)

        n_ir = sum(1 for a, _, _ in evs if a in (ir_id, subseq_ir_id))
        n_cir = sum(1 for a, _, _ in evs if a == cancel_ir_id)
        net_ir = max(0, n_ir - n_cir)

        n_clear = sum(1 for a, _, _ in evs if a == clear_id)

        if net_gr > 0 and net_ir > net_gr:
            bpic_expected_exceeds += 1
        elif net_gr <= 0 and n_clear > 0:
            bpic_expected_cleared_no_gr += 1
        elif net_gr <= 0 and net_ir > 0:
            bpic_expected_invoiced_no_gr_uncleared += 1

        po_ts = next((t for a, t, _ in evs if a == po_create_id), evs[0][1] if evs else 0)
        po_date = _epoch_min_to_iso(po_ts)

        # In BPIC19, event values are anonymized item values rather than physical counts,
        # so matching runs on normalized count units (1 unit per net event, 100.0 per unit).
        po_ordered_units = float(max(1, net_gr))

        item_rows.append(
            {
                "internal_part_num": sku,
                "part_description": f"BPIC19 {cat_name}",
                "base_uom": "EA",
                "standard_cost": 100.0,
            }
        )
        po_rows.append(
            {
                "po_line_id": item_id,
                "po_number": po_num,
                "line_number": line_num,
                "supplier_id": "BPIC-VENDOR",
                "internal_part_num": sku,
                "ordered_qty": po_ordered_units,
                "ordered_uom": "EA",
                "unit_price": 100.0,
                "order_date": po_date,
                "po_line_status": "OPEN",
            }
        )

        # Emit one ASN/GRN row representing net verified Goods Receipts (0 if cancelled/missing)
        if net_gr > 0:
            gr_ts = next((t for a, t, _ in evs if a == gr_id), po_ts)
            asn_rows.append(
                {
                    "asn_line_id": f"GRN-{item_id}",
                    "asn_number": f"GRN-{po_num}-{line_num}",
                    "supplier_id": "BPIC-VENDOR",
                    "po_number_ref": po_num,
                    "po_line_number_ref": line_num,
                    "raw_supplier_sku": sku,
                    "raw_shipped_qty": float(net_gr),
                    "raw_shipped_uom": "EA",
                    "raw_shipment_date": _epoch_min_to_iso(gr_ts),
                    "raw_eta_date": _epoch_min_to_iso(gr_ts),
                    "legacy_etl_status": "PASS_GRN",
                }
            )

        # Emit invoice rows representing net Invoice Receipts (or Clear-without-IR anomalies)
        eff_ir_count = net_ir if net_ir > 0 else (1 if n_clear > 0 else 0)
        if eff_ir_count > 0:
            ir_ts = next((t for a, t, _ in evs if a in (ir_id, subseq_ir_id, clear_id)), po_ts)
            inv_rows.append(
                {
                    "invoice_line_id": f"INV-{item_id}",
                    "invoice_number": f"INV-{item_id}",
                    "invoice_date": _epoch_min_to_iso(ir_ts),
                    "supplier_id": "BPIC-VENDOR",
                    "po_number_ref": po_num,
                    "po_line_number_ref": line_num,
                    "grn_number_ref": f"GRN-{po_num}-{line_num}" if net_gr > 0 else "",
                    "raw_supplier_sku": sku,
                    "billed_qty": float(eff_ir_count),
                    "billed_uom": "EA",
                    "billed_unit_price": 100.0,
                    "billed_line_amount": float(eff_ir_count * 100.0),
                    "invoice_status": "POSTED",
                }
            )

    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp:
        reset_shared_clients()
        client = TonoplastClient(data_dir=tmp, db_path=":memory:", demo_mode=False)
        client.connect()
        try:
            for tbl, rows in (
                ("ITEM_MASTER", item_rows),
                ("PURCHASE_ORDER_LINES", po_rows),
                ("ASN_LINES_RAW", asn_rows),
                ("SUPPLIER_INVOICES", inv_rows),
            ):
                report = validate_and_prepare_table(pd.DataFrame(rows), tbl)
                if not report.is_valid:
                    raise RuntimeError(f"{tbl} validation failed: {report.missing_required}")
                client.ingest_table(tbl, report.dataframe, persist_csv=False)

            marts = client.compute_analytical_marts()
            ap_df = marts["ap_reconciliation_mart"]
            verdict_counts = Counter(ap_df["ap_verdict"].tolist())
            flagged_df = ap_df[ap_df["ap_verdict"] != "CLEAN_3WAY_MATCH"]
        finally:
            client.close()
            reset_shared_clients()
    elapsed_s = round(time.perf_counter() - t0, 3)

    return {
        "dataset": "BPI Challenge 2019 Real Enterprise SAP P2P (5,000-item CC BY 4.0 sample)",
        "source_doi": "10.4121/uuid:d06aff4b-79f0-45e6-8ec8-e19730c248f1",
        "total_sample_po_items": len(items),
        "total_full_log_events_covered": total_events,
        "three_way_po_items_evaluated": three_way_item_count,
        "grn_items_loaded": len(asn_rows),
        "invoice_items_loaded": len(inv_rows),
        "tonoplast_reconcile_seconds": elapsed_s,
        "bpic_ground_truth": {
            "invoices_exceed_receipts": bpic_expected_exceeds,
            "cleared_without_gr": bpic_expected_cleared_no_gr,
            "invoiced_without_gr_uncleared": bpic_expected_invoiced_no_gr_uncleared,
            "expected_total_ap_overbill_or_unreceipted": bpic_expected_exceeds + bpic_expected_cleared_no_gr + bpic_expected_invoiced_no_gr_uncleared,
            "published_sample_expected": payload["expected"]["controls"],
        },
        "tonoplast_verdicts": dict(verdict_counts),
        "tonoplast_flagged_invoice_items": int(len(flagged_df)),
        "tonoplast_invoice_exceeds_grn": int(verdict_counts.get("INVOICE_EXCEEDS_GRN", 0)),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=Path, default=DEFAULT_SAMPLE)
    args = parser.parse_args()
    print(json.dumps(run_benchmark(args.sample), indent=2))
