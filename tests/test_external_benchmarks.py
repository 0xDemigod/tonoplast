"""Regression tests derived from real-world procurement and SAP P2P external benchmarks."""

from __future__ import annotations

import pandas as pd
import pytest

from tonoplast.engine import TonoplastClient, reset_shared_clients
from tonoplast.engine.harmonizer import UOM_SYNONYM_MAP, normalize_uom_quantity
from tonoplast.ingestion import auto_map_columns, validate_and_prepare_table


def test_public_procurement_po_headers_and_blank_unit_price_warning() -> None:
    df = pd.DataFrame(
        [
            {
                "PURCHASE_ORDER": "DO740009121807162",
                "COMMODITY": "20084125006",
                "QUANTITY": "3",
                "UNIT_OF_MEASURE": "DZ",
                "UNIT_PRICE": "26.4",
                "AWARD_DATE": "12/18/2009",
                "VENDOR_CODE": "MIL3235500",
            },
            {
                "PURCHASE_ORDER": "DO820011011908663",
                "COMMODITY": "20072",
                "QUANTITY": "0",
                "UNIT_OF_MEASURE": "",
                "UNIT_PRICE": None,
                "AWARD_DATE": "01/19/2011",
                "VENDOR_CODE": "IMA8318493",
            },
        ]
    )

    mapped, rename_map = auto_map_columns(df, "PURCHASE_ORDER_LINES")
    assert rename_map == {
        "PURCHASE_ORDER": "po_number",
        "COMMODITY": "internal_part_num",
        "QUANTITY": "ordered_qty",
        "UNIT_OF_MEASURE": "ordered_uom",
        "UNIT_PRICE": "unit_price",
        "AWARD_DATE": "order_date",
        "VENDOR_CODE": "supplier_id",
    }
    assert set(rename_map.values()).issubset(set(mapped.columns))

    report = validate_and_prepare_table(df, "PURCHASE_ORDER_LINES", date_format="MM/DD/YYYY")
    assert report.is_valid is True
    assert report.rows_loaded == 2
    assert any("empty/NA value(s)" in w and "unit_price" in w for w in report.warnings)
    assert not any("Column 'unit_price' omitted" in w for w in report.warnings)
    assert report.dataframe.iloc[1]["unit_price"] == 0.0
    assert str(report.dataframe.iloc[0]["order_date"]) == "2009-12-18"


def test_real_world_uom_synonyms_and_imperial_conversions() -> None:
    assert UOM_SYNONYM_MAP["DZ"] == "DZN"
    assert UOM_SYNONYM_MAP["CART"] == "CTN"
    assert UOM_SYNONYM_MAP["RL"] == "ROLL"
    assert UOM_SYNONYM_MAP["GALLON"] == "GAL"

    assert normalize_uom_quantity(2.0, "DZ", "EA") == 24.0
    assert normalize_uom_quantity(3.0, "CART", "EA", pack_size_ea=24.0) == 72.0
    assert normalize_uom_quantity(1.0, "GAL", "LTR") == pytest.approx(3.785, abs=0.001)
    assert normalize_uom_quantity(10.0, "FT", "MTR") == pytest.approx(3.048, abs=0.001)
    assert normalize_uom_quantity(10.0, "YD", "MTR") == pytest.approx(9.144, abs=0.001)


def test_bpic2019_style_p2p_cancel_gr_and_excess_invoice_catch(tmp_path) -> None:
    reset_shared_clients()
    client = TonoplastClient(data_dir=str(tmp_path), db_path=":memory:", demo_mode=False)
    client.connect()
    client.bootstrap_schema_and_data()
    try:
        items = validate_and_prepare_table(
            pd.DataFrame(
                [
                    {"internal_part_num": "BPIC-MAT-1", "part_description": "3-way after GR", "base_uom": "EA", "standard_cost": 100.0},
                    {"internal_part_num": "BPIC-MAT-2", "part_description": "Cleared no GR", "base_uom": "EA", "standard_cost": 100.0},
                ]
            ),
            "ITEM_MASTER",
        ).dataframe
        pos = validate_and_prepare_table(
            pd.DataFrame(
                [
                    {"po_line_id": "2000_1", "po_number": "2000", "line_number": 1, "supplier_id": "V1", "internal_part_num": "BPIC-MAT-1", "ordered_qty": 1.0, "ordered_uom": "EA", "unit_price": 100.0},
                    {"po_line_id": "2001_1", "po_number": "2001", "line_number": 1, "supplier_id": "V1", "internal_part_num": "BPIC-MAT-2", "ordered_qty": 1.0, "ordered_uom": "EA", "unit_price": 100.0},
                ]
            ),
            "PURCHASE_ORDER_LINES",
        ).dataframe
        # PO 2000 had 1 net GR; PO 2001 had GR cancelled (0 net GR)
        asns = validate_and_prepare_table(
            pd.DataFrame(
                [
                    {"asn_line_id": "GR-2000", "asn_number": "GRN-2000", "supplier_id": "V1", "po_number_ref": "2000", "po_line_number_ref": 1, "raw_supplier_sku": "BPIC-MAT-1", "raw_shipped_qty": 1.0, "raw_shipped_uom": "EA", "legacy_etl_status": "PASS_GRN"},
                ]
            ),
            "ASN_LINES_RAW",
        ).dataframe
        invs = validate_and_prepare_table(
            pd.DataFrame(
                [
                    {"invoice_line_id": "INV-1", "invoice_number": "INV-2000", "invoice_date": "2018-05-01", "supplier_id": "V1", "po_number_ref": "2000", "po_line_number_ref": 1, "raw_supplier_sku": "BPIC-MAT-1", "billed_qty": 2.0, "billed_uom": "EA", "billed_unit_price": 100.0, "billed_line_amount": 200.0},
                    {"invoice_line_id": "INV-2", "invoice_number": "INV-2001", "invoice_date": "2018-05-02", "supplier_id": "V1", "po_number_ref": "2001", "po_line_number_ref": 1, "raw_supplier_sku": "BPIC-MAT-2", "billed_qty": 1.0, "billed_uom": "EA", "billed_unit_price": 100.0, "billed_line_amount": 100.0},
                ]
            ),
            "SUPPLIER_INVOICES",
        ).dataframe

        for tbl, df in (("ITEM_MASTER", items), ("PURCHASE_ORDER_LINES", pos), ("ASN_LINES_RAW", asns), ("SUPPLIER_INVOICES", invs)):
            client.ingest_table(tbl, df, persist_csv=False)

        ap = client.compute_analytical_marts()["ap_reconciliation_mart"]
        verdicts = dict(zip(ap["invoice_number"], ap["ap_verdict"]))
        assert verdicts == {
            "INV-2000": "INVOICE_EXCEEDS_GRN",
            "INV-2001": "INVOICE_EXCEEDS_GRN",
        }
    finally:
        client.close()
        reset_shared_clients()
