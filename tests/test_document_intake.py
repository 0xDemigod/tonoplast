"""End-to-end tests for layout-aware PDF, e-invoice XML, and local OCR document intake."""

from __future__ import annotations

import builtins
from io import BytesIO
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest
from PIL import Image, ImageDraw

from tonoplast.api.server import create_app
from tonoplast.cli import main as cli_main
from tonoplast.engine.client import TonoplastClient, reset_shared_clients
from tonoplast.ingestion.doc_intake import (
    extract_any_document,
    extract_header_metadata,
    extract_price_basis_divisor,
    promote_header_metadata_to_df,
    split_qty_and_uom,
)
from tonoplast.ingestion.einvoice_xml import parse_einvoice_xml_bytes
from tonoplast.ingestion.loader import validate_and_prepare_table

ZUGFERD_CORPUS_DIR = (
    Path(__file__).resolve().parents[1]
    / "qa"
    / "external_benchmarks"
    / "downloads"
    / "zugferd_corpus"
)


def _pdf_escape(text: str) -> bytes:
    safe = (
        text.encode("latin-1", "replace")
        .decode("latin-1")
        .replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
    )
    return safe.encode("latin-1")


def _build_text_pdf_bytes(
    text_items: List[Tuple[float, float, str]],
    *,
    embedded_files: Optional[List[Tuple[str, bytes]]] = None,
    page_width: float = 595.0,
    page_height: float = 842.0,
) -> bytes:
    """Create a deterministic PDF 1.4 with vector positioned text and optional PDF/A-3 XML attachments."""
    stream_lines = ["BT", "/F1 9 Tf"]
    for x, y, txt in text_items:
        stream_lines.append(f"1 0 0 1 {x:.1f} {y:.1f} Tm ({_pdf_escape(txt).decode('latin-1')}) Tj")
    stream_lines.append("ET")
    content_bytes = "\n".join(stream_lines).encode("latin-1")

    objects: Dict[int, bytes] = {}
    catalog_parts = ["/Type /Catalog", "/Pages 2 0 R"]

    objects[2] = b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"
    objects[3] = (
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_width:.0f} {page_height:.0f}] "
        f"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
    ).encode("latin-1")
    objects[4] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    objects[5] = (
        f"<< /Length {len(content_bytes)} >>\nstream\n".encode("latin-1")
        + content_bytes
        + b"\nendstream"
    )

    if embedded_files:
        next_obj = 6
        names_entries: List[str] = []
        for fname, payload in embedded_files:
            stream_obj_id = next_obj
            fspec_obj_id = next_obj + 1
            next_obj += 2
            objects[stream_obj_id] = (
                f"<< /Type /EmbeddedFile /Length {len(payload)} >>\nstream\n".encode("latin-1")
                + payload
                + b"\nendstream"
            )
            esc_name = _pdf_escape(fname).decode("latin-1")
            objects[fspec_obj_id] = (
                f"<< /Type /Filespec /F ({esc_name}) /UF ({esc_name}) "
                f"/EF << /F {stream_obj_id} 0 R /UF {stream_obj_id} 0 R >> >>"
            ).encode("latin-1")
            names_entries.append(f"({esc_name}) {fspec_obj_id} 0 R")

        ef_tree_id = next_obj
        names_dict_id = next_obj + 1
        objects[ef_tree_id] = f"<< /Names [{' '.join(names_entries)}] >>".encode("latin-1")
        objects[names_dict_id] = f"<< /EmbeddedFiles {ef_tree_id} 0 R >>".encode("latin-1")
        catalog_parts.append(f"/Names {names_dict_id} 0 R")

    objects[1] = f"<< {' '.join(catalog_parts)} >>".encode("latin-1")

    max_id = max(objects.keys())
    chunks: List[bytes] = [b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"]
    offsets: Dict[int, int] = {}
    pos = len(chunks[0])
    for obj_id in range(1, max_id + 1):
        offsets[obj_id] = pos
        raw_obj = f"{obj_id} 0 obj\n".encode("latin-1") + objects[obj_id] + b"\nendobj\n"
        chunks.append(raw_obj)
        pos += len(raw_obj)

    xref_pos = pos
    xref_lines = [f"xref\n0 {max_id + 1}\n0000000000 65535 f \n"]
    for obj_id in range(1, max_id + 1):
        xref_lines.append(f"{offsets[obj_id]:010d} 00000 n \n")
    chunks.append("".join(xref_lines).encode("latin-1"))
    chunks.append(
        f"trailer\n<< /Size {max_id + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    return b"".join(chunks)


def _sample_cii_xml(
    *,
    invoice_no: str = "INV-XML-2026-01",
    po_no: str = "PO-8801",
    lines: Optional[List[Tuple[str, str, float, str, float, float]]] = None,
    basis_qty: float = 1.0,
) -> bytes:
    items = lines or [
        ("XML-SKU-1", "Precision Valve Body", 10.0, "KGM", 25.0, 250.0),
        ("XML-SKU-2", "Stainless Bolt Pack", 5.0, "H87", 12.0, 60.0),
    ]
    net_total = sum(row[5] for row in items)
    line_blocks: List[str] = []
    for idx, (sku, desc, qty, uom, price, total) in enumerate(items, start=1):
        line_blocks.append(
            f"""
    <ram:IncludedSupplyChainTradeLineItem>
      <ram:AssociatedDocumentLineDocument><ram:LineID>{idx}</ram:LineID></ram:AssociatedDocumentLineDocument>
      <ram:SpecifiedTradeProduct>
        <ram:SellerAssignedID>{sku}</ram:SellerAssignedID>
        <ram:Name>{desc}</ram:Name>
      </ram:SpecifiedTradeProduct>
      <ram:SpecifiedLineTradeAgreement>
        <ram:BuyerOrderReferencedDocument>
          <ram:IssuerAssignedID>{po_no}</ram:IssuerAssignedID>
          <ram:LineID>{idx}</ram:LineID>
        </ram:BuyerOrderReferencedDocument>
        <ram:NetPriceProductTradePrice>
          <ram:ChargeAmount>{price:.4f}</ram:ChargeAmount>
          <ram:BasisQuantity unitCode="{uom}">{basis_qty:.4f}</ram:BasisQuantity>
        </ram:NetPriceProductTradePrice>
      </ram:SpecifiedLineTradeAgreement>
      <ram:SpecifiedLineTradeDelivery>
        <ram:BilledQuantity unitCode="{uom}">{qty:.4f}</ram:BilledQuantity>
      </ram:SpecifiedLineTradeDelivery>
      <ram:SpecifiedLineTradeSettlement>
        <ram:SpecifiedTradeSettlementLineMonetarySummation>
          <ram:LineTotalAmount>{total:.2f}</ram:LineTotalAmount>
        </ram:SpecifiedTradeSettlementLineMonetarySummation>
      </ram:SpecifiedLineTradeSettlement>
    </ram:IncludedSupplyChainTradeLineItem>"""
        )

    xml_str = f"""<?xml version="1.0" encoding="UTF-8"?>
<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
  xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
  xmlns:udt="urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100">
  <rsm:ExchangedDocument>
    <ram:ID>{invoice_no}</ram:ID>
    <ram:TypeCode>380</ram:TypeCode>
    <ram:IssueDateTime><udt:DateTimeString format="102">20260518</udt:DateTimeString></ram:IssueDateTime>
  </rsm:ExchangedDocument>
  <rsm:SupplyChainTradeTransaction>
    {''.join(line_blocks)}
    <ram:ApplicableHeaderTradeAgreement>
      <ram:SellerTradeParty><ram:ID>SUP-XML-99</ram:ID><ram:Name>EuroTech Components</ram:Name></ram:SellerTradeParty>
      <ram:BuyerOrderReferencedDocument><ram:IssuerAssignedID>{po_no}</ram:IssuerAssignedID></ram:BuyerOrderReferencedDocument>
    </ram:ApplicableHeaderTradeAgreement>
    <ram:ApplicableHeaderTradeDelivery />
    <ram:ApplicableHeaderTradeSettlement>
      <ram:InvoiceCurrencyCode>EUR</ram:InvoiceCurrencyCode>
      <ram:SpecifiedTradeSettlementHeaderMonetarySummation>
        <ram:TaxBasisTotalAmount>{net_total:.2f}</ram:TaxBasisTotalAmount>
        <ram:GrandTotalAmount>{net_total:.2f}</ram:GrandTotalAmount>
        <ram:DuePayableAmount>{net_total:.2f}</ram:DuePayableAmount>
      </ram:SpecifiedTradeSettlementHeaderMonetarySummation>
    </ram:ApplicableHeaderTradeSettlement>
  </rsm:SupplyChainTradeTransaction>
</rsm:CrossIndustryInvoice>"""
    return xml_str.encode("utf-8")


def _sample_ubl_xml() -> bytes:
    return b"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
  xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
  xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
  <cbc:ID>UBL-2026-44</cbc:ID>
  <cbc:IssueDate>2026-06-02</cbc:IssueDate>
  <cbc:DocumentCurrencyCode>USD</cbc:DocumentCurrencyCode>
  <cac:OrderReference><cbc:ID>PO-UBL-55</cbc:ID></cac:OrderReference>
  <cac:AccountingSupplierParty>
    <cac:Party><cac:PartyName><cbc:Name>Nordic Motors AB</cbc:Name></cac:PartyName></cac:Party>
  </cac:AccountingSupplierParty>
  <cac:LegalMonetaryTotal>
    <cbc:TaxExclusiveAmount currencyID="USD">420.00</cbc:TaxExclusiveAmount>
    <cbc:PayableAmount currencyID="USD">420.00</cbc:PayableAmount>
  </cac:LegalMonetaryTotal>
  <cac:InvoiceLine>
    <cbc:ID>1</cbc:ID>
    <cbc:InvoicedQuantity unitCode="C62">12</cbc:InvoicedQuantity>
    <cbc:LineExtensionAmount currencyID="USD">420.00</cbc:LineExtensionAmount>
    <cac:Item>
      <cbc:Name>Rotor Shaft Assembly</cbc:Name>
      <cac:SellersItemIdentification><cbc:ID>RSA-900</cbc:ID></cac:SellersItemIdentification>
    </cac:Item>
    <cac:Price>
      <cbc:PriceAmount currencyID="USD">35.00</cbc:PriceAmount>
      <cbc:BaseQuantity unitCode="C62">1</cbc:BaseQuantity>
    </cac:Price>
  </cac:InvoiceLine>
</Invoice>"""


def _build_quote_image(skew_deg: float = -2.2) -> Image.Image:
    """Render a clean crisp vendor quote image (table + headers) and optionally tilt it."""
    img = Image.new("RGB", (1300, 760), color=(252, 252, 250))
    draw = ImageDraw.Draw(img)

    lines = [
        (60, 45, "SUPPLIER QUOTATION / TAX INVOICE"),
        (60, 95, "Invoice No: INV-WA-7721"),
        (560, 95, "Date: 19/05/2026"),
        (60, 135, "Purchase Order: PO-WA-3301"),
        (560, 135, "Supplier: Omega Fasteners Ltd"),
        (60, 220, "SKU"),
        (290, 220, "Description"),
        (680, 220, "Qty"),
        (810, 220, "UOM"),
        (960, 220, "Price"),
        (60, 275, "BRG-6204"),
        (290, 275, "Ball Bearing 6204"),
        (680, 275, "10"),
        (810, 275, "EA"),
        (960, 275, "25.00"),
        (60, 330, "SEAL-19"),
        (290, 330, "Viton Oil Seal"),
        (680, 330, "5"),
        (810, 330, "BOX"),
        (960, 330, "120.00"),
        (60, 430, "Subtotal: 850.00"),
    ]
    for x, y, txt in lines:
        draw.text((x, y), txt, fill=(15, 18, 22), font_size=26)

    if skew_deg != 0.0:
        img = img.rotate(skew_deg, resample=Image.Resampling.BICUBIC, fillcolor=(248, 248, 246))
    return img


def test_split_qty_and_uom_and_price_basis_deterministic() -> None:
    assert split_qty_and_uom("20 Stk") == ("20", "STK")
    assert split_qty_and_uom("5Unit(s)") == ("5", "UNIT")
    assert split_qty_and_uom("24.150 kg") == ("24.150", "KG")
    assert split_qty_and_uom("-5,0000 Stk.") == ("-5,0000", "STK")
    assert split_qty_and_uom("NotAvailable") == ("NotAvailable", None)

    assert extract_price_basis_divisor("Preis / 1000 kg") == 1000.0
    assert extract_price_basis_divisor("Net Price per 100 pcs") == 100.0
    assert extract_price_basis_divisor("Unit Price EUR") == 1.0


def test_multilingual_header_kv_extraction_and_honest_promotion() -> None:
    raw_text = (
        "Tax Invoice / Rechnung\n"
        "Invoice No: INV-2026-09\n"
        "Purchase Order: PO-7788\n"
        "Rechnungsdatum: 14.03.2026\n"
        "GSTIN: 27ABCDE1234F1Z5\n"
        "Supplier Name: Apex Fasteners Pvt Ltd\n"
    )
    headers = extract_header_metadata([(1, raw_text)])
    assert headers["invoice_number"].value == "INV-2026-09"
    assert headers["po_number_ref"].value == "PO-7788"
    assert headers["invoice_date"].value == "14.03.2026"
    assert "supplier_id" in headers

    # Also handle borderless bill with NO PO reference without inventing one
    no_po_text = "InvoiceNo:INV-NOPO-7\nInvoice Date: 2026-05-01\nSupplier: Solis Bearings\n"
    no_po_headers = extract_header_metadata([(1, no_po_text)])
    assert no_po_headers["invoice_number"].value == "INV-NOPO-7"

    import pandas as pd

    df = pd.DataFrame([{"Description": "Heavy Roller", "Qty": "4", "Amount": "400.00"}])
    promoted, warns = promote_header_metadata_to_df(df, "SUPPLIER_INVOICES", no_po_headers)
    assert promoted["invoice_number"].tolist() == ["INV-NOPO-7"]
    assert promoted["po_number_ref"].tolist() == [""]
    assert promoted["billed_unit_price"].tolist() == ["0"]
    assert any("NO_PO_REFERENCE_IN_DOCUMENT" in w for w in warns)

    prep = validate_and_prepare_table(promoted, "SUPPLIER_INVOICES")
    assert prep.is_valid
    assert prep.dataframe["raw_supplier_sku"].tolist() == ["Heavy Roller"]


def test_borderless_pdf_multiline_header_qty_uom_basis_and_footer_strip() -> None:
    items = [
        # Document header block above table
        (45, 790, "COMMERCIAL INVOICE"),
        (45, 760, "Invoice No: INV-BL-101"),
        (330, 760, "Invoice Date: 15.05.2026"),
        (45, 742, "Purchase Order: PO-4455"),
        (330, 742, "Supplier: Alpine Gears GmbH"),
        # Multi-line borderless table header (2 vertical Y bands)
        (45, 670, "Art-Nr"),
        (140, 670, "Beschreibung"),
        (325, 670, "Menge"),
        (420, 670, "Nettopreis"),
        (495, 670, "Netto"),
        (45, 658, "Lieferant"),
        (420, 658, "per 100"),
        # Line 1 with wrapped description and compound Qty+UOM
        (45, 625, "SKU-001"),
        (140, 625, "Steel Flanged"),
        (325, 625, "20 Stk"),
        (420, 625, "150,00"),
        (495, 625, "30,00"),
        (140, 613, "Bearing Kit"),
        # Line 2 with compact Unit(s)
        (45, 585, "SKU-002"),
        (140, 585, "Copper Seal"),
        (325, 585, "5Unit(s)"),
        (420, 585, "80,00"),
        (495, 585, "4,00"),
        # Summary footer lines that must not leak as line items
        (325, 540, "Subtotal"),
        (495, 540, "34,00"),
        (325, 524, "VAT 19%"),
        (495, 524, "6,46"),
    ]
    pdf_bytes = _build_text_pdf_bytes(items)
    res = extract_any_document(pdf_bytes, filename="borderless_invoice.pdf", extraction_mode="layout")
    assert res.media_kind == "pdf_text"
    assert res.extraction_method == "layout_words"
    assert res.suggested_table == "SUPPLIER_INVOICES"
    assert len(res.primary_df) == 2

    report = validate_and_prepare_table(res.primary_df, "SUPPLIER_INVOICES")
    assert report.is_valid, f"Validation errors: missing={report.missing_required}, warns={report.warnings}"
    assert report.rows_loaded == 2

    prep = report.dataframe
    assert prep["invoice_number"].tolist() == ["INV-BL-101", "INV-BL-101"]
    assert prep["po_number_ref"].tolist() == ["PO-4455", "PO-4455"]
    assert prep["billed_uom"].tolist() == ["STK", "UNIT"]
    assert float(prep["billed_qty"].iloc[0]) == pytest.approx(20.0)
    # Price basis "per 100" divides 150.00 -> 1.50
    assert float(prep["billed_unit_price"].iloc[0]) == pytest.approx(1.50)


def test_borderless_no_po_invoice_flows_to_unmatched_po_in_duckdb() -> None:
    items = [
        (45, 780, "Invoice No: INV-NOPO-301"),
        (330, 780, "Invoice Date: 2026-05-20"),
        (45, 760, "Supplier: Solis Precision"),
        (45, 690, "SKU"),
        (170, 690, "Description"),
        (340, 690, "Qty"),
        (420, 690, "Unit Price"),
        (500, 690, "Amount"),
        (45, 655, "SOL-100"),
        (170, 655, "Drive Shaft"),
        (340, 655, "3"),
        (420, 655, "45.00"),
        (500, 655, "135.00"),
    ]
    pdf_bytes = _build_text_pdf_bytes(items)
    res = extract_any_document(pdf_bytes, filename="no_po_bill.pdf", target_table="SUPPLIER_INVOICES")
    report = validate_and_prepare_table(res.primary_df, "SUPPLIER_INVOICES")
    assert report.is_valid
    assert any("NO_PO_REFERENCE_IN_DOCUMENT" in w for w in report.warnings)

    client = TonoplastClient(db_path=":memory:", demo_mode=False)
    try:
        client.bootstrap_schema_and_data()
        rows_loaded = client.ingest_table("SUPPLIER_INVOICES", report.dataframe)
        assert rows_loaded == 1
        marts = client.compute_analytical_marts()
        ap_df = marts["ap_reconciliation_mart"]
        assert len(ap_df) == 1
        assert ap_df.iloc[0]["ap_verdict"] == "UNMATCHED_PO"
    finally:
        client.close()


def test_xml_xxe_blocked_and_cii_ubl_parsed() -> None:
    xxe = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><Invoice/>'
    with pytest.raises(ValueError, match="XXE"):
        parse_einvoice_xml_bytes(xxe, "malicious.xml")

    cii_df, cii_hdrs, _, cii_meta = parse_einvoice_xml_bytes(
        _sample_cii_xml(basis_qty=10.0),
        "factur-x.xml",
    )
    assert len(cii_df) == 2
    assert cii_hdrs["invoice_number"].value == "INV-XML-2026-01"
    assert cii_meta["line_count"] == 2
    assert cii_df.iloc[0]["billed_uom"] == "KG"
    # ChargeAmount=25 / BasisQuantity=10 -> 2.5
    assert float(cii_df.iloc[0]["billed_unit_price"]) == pytest.approx(2.5)

    ubl_df, ubl_hdrs, _, _ = parse_einvoice_xml_bytes(_sample_ubl_xml(), "ubl.xml")
    assert len(ubl_df) == 1
    assert ubl_hdrs["invoice_number"].value == "UBL-2026-44"
    assert ubl_df.iloc[0]["billed_uom"] == "EA"
    assert validate_and_prepare_table(ubl_df, "SUPPLIER_INVOICES").is_valid


def test_hybrid_pdf_xml_visual_mismatch_and_mode_switching() -> None:
    # Visual table shows 1 line while embedded XML has 2 lines -> mismatch warning surfaced
    visual_items = [
        (45, 780, "Invoice No: INV-XML-2026-01"),
        (330, 780, "PO Number: PO-8801"),
        (45, 760, "Date: 18.05.2026"),
        (45, 690, "SKU"),
        (170, 690, "Description"),
        (340, 690, "Qty"),
        (420, 690, "Unit Price"),
        (500, 690, "Amount"),
        (45, 655, "VIS-ONLY-1"),
        (170, 655, "Visual Row"),
        (340, 655, "5"),
        (420, 655, "10.00"),
        (500, 655, "50.00"),
    ]
    hybrid_pdf = _build_text_pdf_bytes(
        visual_items,
        embedded_files=[("factur-x.xml", _sample_cii_xml())],
    )

    auto_res = extract_any_document(hybrid_pdf, filename="hybrid.pdf", extraction_mode="auto")
    assert auto_res.media_kind == "pdf_hybrid_xml"
    assert auto_res.extraction_method == "einvoice_xml:factur-x.xml"
    assert len(auto_res.primary_df) == 2
    assert len(auto_res.candidate_tables) >= 2
    assert any("XML_VISUAL_MISMATCH" in w for w in auto_res.xml_visual_discrepancies)

    # Choosing candidate table_index=1 switches cleanly to the visual layout table
    vis_selected = extract_any_document(
        hybrid_pdf,
        filename="hybrid.pdf",
        extraction_mode="auto",
        table_index=1,
    )
    assert vis_selected.extraction_method == "layout_words"
    assert len(vis_selected.primary_df) == 1
    assert vis_selected.primary_df.iloc[0]["SKU"] == "VIS-ONLY-1"

    # Forcing layout mode ignores embedded XML completely
    layout_only = extract_any_document(hybrid_pdf, filename="hybrid.pdf", extraction_mode="layout")
    assert layout_only.media_kind == "pdf_text"
    assert layout_only.extraction_method == "layout_words"
    assert layout_only.xml_visual_discrepancies == []


def test_skewed_whatsapp_quote_photo_local_rapidocr() -> None:
    pytest.importorskip("rapidocr_onnxruntime")
    buf = BytesIO()
    _build_quote_image(skew_deg=-2.0).save(buf, format="JPEG", quality=92)

    res = extract_any_document(
        buf.getvalue(),
        filename="whatsapp_quote.jpg",
        target_table="SUPPLIER_INVOICES",
        extraction_mode="ocr",
    )
    assert res.media_kind == "image"
    assert res.extraction_method.startswith("ocr_image:")
    assert res.overall_confidence >= 0.75
    assert len(res.primary_df) >= 2

    report = validate_and_prepare_table(res.primary_df, "SUPPLIER_INVOICES")
    assert report.is_valid, f"Missing: {report.missing_required}, warns={report.warnings}"
    assert report.rows_loaded >= 2


def test_scanned_image_only_pdf_auto_falls_back_to_ocr() -> None:
    pytest.importorskip("pypdfium2")
    pytest.importorskip("rapidocr_onnxruntime")
    buf = BytesIO()
    _build_quote_image(skew_deg=0.0).save(buf, format="PDF", resolution=150.0)

    res = extract_any_document(
        buf.getvalue(),
        filename="scanned_vendor_bill.pdf",
        target_table="SUPPLIER_INVOICES",
        extraction_mode="auto",
    )
    assert res.media_kind == "pdf_scanned"
    assert res.extraction_method.startswith("ocr_pdf:")
    assert len(res.primary_df) >= 2

    report = validate_and_prepare_table(res.primary_df, "SUPPLIER_INVOICES")
    assert report.is_valid


def test_low_ocr_confidence_warns_without_fabricating_values() -> None:
    def _mock_low_conf_ocr(_img: Any) -> Tuple[List[Tuple[List[List[float]], str, float]], str]:
        dets = [
            ([[40, 40], [320, 40], [320, 62], [40, 62]], "Invoice No: INV-OCR-8", 0.50),
            ([[40, 70], [320, 70], [320, 92], [40, 92]], "Purchase Order: PO-12", 0.55),
            ([[40, 140], [120, 140], [120, 162], [40, 162]], "SKU", 0.50),
            ([[260, 140], [360, 140], [360, 162], [260, 162]], "Qty", 0.50),
            ([[440, 140], [560, 140], [560, 162], [440, 162]], "Price", 0.50),
            ([[40, 185], [140, 185], [140, 207], [40, 207]], "X-10", 0.42),
            ([[260, 185], [320, 185], [320, 207], [260, 207]], "8", 0.44),
            ([[440, 185], [520, 185], [520, 207], [440, 207]], "19.50", 0.41),
        ]
        return dets, "mock_ocr"

    buf = BytesIO()
    Image.new("RGB", (900, 400), color="white").save(buf, format="PNG")
    res = extract_any_document(
        buf.getvalue(),
        filename="dim_photo.png",
        target_table="SUPPLIER_INVOICES",
        ocr_runner=_mock_low_conf_ocr,
    )
    assert res.overall_confidence < 0.75
    assert any("LOW_OCR_CONFIDENCE" in w for w in res.warnings)
    assert len(res.primary_df) == 1


def test_missing_ocr_extra_fails_cleanly_while_csv_unaffected(monkeypatch: pytest.MonkeyPatch) -> None:
    import tonoplast.ingestion.ocr_intake as ocr_intake

    monkeypatch.setattr(ocr_intake, "_RAPIDOCR_ENGINE", None)
    orig_import = builtins.__import__

    def _blocked_ocr_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name.startswith(("rapidocr_onnxruntime", "pytesseract")):
            raise ImportError(f"Simulated missing extra for {name}")
        return orig_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _blocked_ocr_import)

    buf = BytesIO()
    Image.new("RGB", (900, 400), color="white").save(buf, format="PNG")
    with pytest.raises(ValueError, match=r"tonoplast\[ocr\]"):
        extract_any_document(buf.getvalue(), filename="photo.png")

    # Core CSV pipeline remains completely unaffected
    import pandas as pd

    csv_df = pd.DataFrame(
        [
            {
                "warehouse_id": "WH-1",
                "internal_part_num": "P-100",
                "wms_physical_counted_qty": 10,
                "unit_cost": 5.0,
            }
        ]
    )
    assert validate_and_prepare_table(csv_df, "WAREHOUSE_INVENTORY_LEDGER").is_valid


def test_api_auto_preview_header_overrides_and_formula_safe_export(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TONOPLAST_DEMO_MODE", "false")
    reset_shared_clients()
    app = create_app(data_dir=str(tmp_path / "raw"), db_path=":memory:", demo_mode=False, shared=False)

    # Borderless invoice with dangerous formula payload in description/SKU cell
    pdf_bytes = _build_text_pdf_bytes(
        [
            (45, 780, "Invoice No: INV-API-10"),
            (330, 780, "Purchase Order: PO-API-20"),
            (45, 760, "Invoice Date: 21/05/2026"),
            (45, 742, "Supplier: FormulaTest Corp"),
            (45, 680, "SKU"),
            (180, 680, "Description"),
            (340, 680, "Qty"),
            (420, 680, "UOM"),
            (490, 680, "Price"),
            (45, 645, "=cmd|' /C calc'!A0"),
            (180, 645, "Injected SKU Name"),
            (340, 645, "4"),
            (420, 645, "EA"),
            (490, 645, "12.50"),
        ]
    )

    with TestClient(app) as tc:
        prev = tc.post(
            "/api/v1/ingest/auto/preview",
            files={"file": ("vendor_bill.pdf", pdf_bytes, "application/pdf")},
        )
        assert prev.status_code == 200, prev.text
        pdata = prev.json()
        assert pdata["table_name"] == "SUPPLIER_INVOICES"
        assert pdata["media_kind"] == "pdf_text"
        assert pdata["is_valid"] is True
        assert pdata["header_fields"]["invoice_number"]["value"] == "INV-API-10"

        # Commit with edited header overrides and check persisted values in DuckDB
        overrides = json.dumps({"invoice_number": "INV-OVR-999", "supplier_id": "SUP-OVR-1"})
        commit = tc.post(
            "/api/v1/ingest/SUPPLIER_INVOICES",
            files={"file": ("vendor_bill.pdf", pdf_bytes, "application/pdf")},
            data={"header_overrides": overrides},
        )
        assert commit.status_code == 200, commit.text
        assert commit.json()["rows_loaded"] == 1

        sql = tc.post(
            "/api/v1/sql/query",
            json={"query": "SELECT invoice_number, supplier_id, raw_supplier_sku FROM tonoplast.SUPPLIER_INVOICES"},
        )
        assert sql.status_code == 200, sql.text
        rows = sql.json()["rows"]
        assert len(rows) == 1
        assert rows[0]["invoice_number"] == "INV-OVR-999"
        assert rows[0]["supplier_id"] == "SUP-OVR-1"

        ap_res = tc.get("/api/v1/ap-discrepancies")
        assert ap_res.status_code == 200
        assert ap_res.json()["count"] == 1
        assert ap_res.json()["items"][0]["ap_verdict"] == "UNMATCHED_PO"

        audit_res = tc.get("/api/v1/audit")
        assert audit_res.status_code == 200
        assert audit_res.json()["chain_valid"] is True
        assert audit_res.json()["count"] >= 0

        # Verify Excel export escapes leading '=' formula in extracted SKU
        export = tc.get("/api/v1/export/reconciliation")
        assert export.status_code == 200
        wb = load_workbook(BytesIO(export.content))
        all_cells = [
            str(cell.value)
            for ws in wb.worksheets
            for row in ws.iter_rows()
            for cell in row
            if cell.value is not None
        ]
        assert not any(val.startswith("=cmd") for val in all_cells)
        assert any(val.startswith("'=cmd") for val in all_cells)

        # Verify hybrid multi-table PDF candidate switching via table_index
        hybrid_bytes = _build_text_pdf_bytes(
            [
                (45, 780, "Invoice No: INV-HYB-1"),
                (330, 780, "PO Number: PO-HYB-1"),
                (45, 680, "SKU"),
                (200, 680, "Qty"),
                (340, 680, "Price"),
                (45, 645, "VIS-ROW"),
                (200, 645, "2"),
                (340, 645, "50.00"),
            ],
            embedded_files=[("factur-x.xml", _sample_cii_xml())],
        )
        p0 = tc.post(
            "/api/v1/ingest/SUPPLIER_INVOICES/preview",
            files={"file": ("hybrid.pdf", hybrid_bytes, "application/pdf")},
            data={"table_index": "0"},
        )
        p1 = tc.post(
            "/api/v1/ingest/SUPPLIER_INVOICES/preview",
            files={"file": ("hybrid.pdf", hybrid_bytes, "application/pdf")},
            data={"table_index": "1"},
        )
        assert p0.status_code == 200 and p1.status_code == 200
        assert p0.json()["extraction_method"] == "einvoice_xml:factur-x.xml"
        assert p1.json()["extraction_method"] == "layout_words"
        assert p1.json()["row_count"] == 1


def test_cli_validate_pdf_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    pdf_path = tmp_path / "borderless_bill.pdf"
    pdf_path.write_bytes(
        _build_text_pdf_bytes(
            [
                (45, 780, "Invoice No: INV-CLI-1"),
                (330, 780, "PO Number: PO-CLI-1"),
                (45, 760, "Invoice Date: 2026-05-22"),
                (45, 680, "SKU"),
                (180, 680, "Qty"),
                (320, 680, "Price"),
                (45, 645, "CLI-10"),
                (180, 645, "7"),
                (320, 645, "11.00"),
            ]
        )
    )

    rc_pdf = cli_main(["validate", str(pdf_path), "--extraction-mode", "layout", "--json"])
    out_pdf = json.loads(capsys.readouterr().out)
    assert rc_pdf == 0
    assert out_pdf["ok"] is True
    assert out_pdf["results"][0]["table"] == "SUPPLIER_INVOICES"
    assert out_pdf["results"][0]["rows_loaded"] == 1


def test_cli_validate_photo_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    pytest.importorskip("rapidocr_onnxruntime")
    photo_path = tmp_path / "quote.jpg"
    _build_quote_image(skew_deg=0.0).save(photo_path, format="JPEG", quality=92)

    rc_img = cli_main(["validate", str(photo_path), "--json"])
    out_img = json.loads(capsys.readouterr().out)
    assert rc_img == 0
    assert out_img["ok"] is True
    assert out_img["results"][0]["table"] == "SUPPLIER_INVOICES"
    assert out_img["results"][0]["rows_loaded"] >= 2


@pytest.mark.skipif(
    not ZUGFERD_CORPUS_DIR.exists(),
    reason="Optional external ZUGFeRD corpus benchmark directory not present locally.",
)
def test_zugferd_corpus_benchmark_regression_gate() -> None:
    from qa.benchmark_external_zugferd import run_benchmark

    layout_report = run_benchmark(ZUGFERD_CORPUS_DIR, extraction_mode="layout")
    assert layout_report["total_pdfs"] >= 150
    assert layout_report["extraction_rate_pct"] >= 90.0
    assert layout_report["valid_invoice_rate_pct"] >= 85.0
    assert layout_report["other_errors_count"] == 0

    auto_report = run_benchmark(ZUGFERD_CORPUS_DIR, extraction_mode="auto")
    assert auto_report["extraction_rate_pct"] == 100.0
    assert auto_report["valid_invoice_rate_pct"] == 100.0
    assert auto_report["other_errors_count"] == 0
