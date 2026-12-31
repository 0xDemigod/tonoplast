"""Deterministic local extractor for ZUGFeRD / Factur-X CII and OASIS UBL e-invoice XML.

Extracts embedded XML attachments from PDF/A-3 files or standalone XML invoices using
Python stdlib ``xml.etree.ElementTree`` with explicit XXE/ENTITY rejection.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import re
from typing import Any, BinaryIO, Dict, List, Optional, Tuple
import xml.etree.ElementTree as ET

import pandas as pd

from tonoplast.ingestion.doc_intake import ExtractedFieldProvenance

_MAX_XML_BYTES = 10 * 1024 * 1024

# UN/ECE Recommendation 20 common commercial codes -> Tonoplast canonical UOMs
UNECE_REC20_UOM_MAP: Dict[str, str] = {
    "C62": "EA",
    "H87": "EA",
    "EA": "EA",
    "PCE": "EA",
    "NAR": "EA",
    "SET": "EA",
    "PR": "PAIR",
    "NPR": "PAIR",
    "DZN": "DZN",
    "GRO": "GROSS",
    "KGM": "KG",
    "GRM": "G",
    "TNE": "MT",
    "LBR": "LB",
    "LTR": "LTR",
    "MLT": "ML",
    "MTR": "MTR",
    "MMT": "MM",
    "FOT": "FT",
    "YRD": "YD",
    "BX": "BOX",
    "XBX": "BOX",
    "PK": "PK",
    "XPK": "PK",
    "CT": "CTN",
    "XCT": "CTN",
    "PF": "PALLET",
    "XPX": "PALLET",
    "RO": "ROLL",
    "XRO": "ROLL",
    "HUR": "HR",
    "DAY": "DAY",
    "LS": "LOT",
    "ZZ": "EA",
}


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _find_child(elem: ET.Element | None, *names: str) -> Optional[ET.Element]:
    if elem is None:
        return None
    target = set(names)
    for child in elem:
        if _local_tag(child.tag) in target:
            return child
    return None


def _find_children(elem: ET.Element | None, *names: str) -> List[ET.Element]:
    if elem is None:
        return []
    target = set(names)
    return [child for child in elem if _local_tag(child.tag) in target]


def _find_descendant_text(elem: ET.Element | None, path: Tuple[str, ...]) -> str:
    cur = elem
    for part in path:
        cur = _find_child(cur, part)
        if cur is None:
            return ""
    return (cur.text or "").strip()


def _validate_xml_safety(raw_bytes: bytes) -> None:
    if len(raw_bytes) > _MAX_XML_BYTES:
        raise ValueError("Embedded e-invoice XML exceeds safe 10 MB size limit.")
    head = raw_bytes[:65536].upper()
    if b"<!ENTITY" in head or b"<!DOCTYPE" in head:
        raise ValueError("XML payload contains disallowed DOCTYPE/ENTITY declaration (XXE blocked).")


def _format_yyyymmdd_or_iso(raw: str) -> str:
    text = (raw or "").strip()
    if re.fullmatch(r"\d{8}", text):
        return f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    return text


def _map_unece_uom(raw_code: str | None) -> str:
    code = (raw_code or "").strip().upper()
    if not code:
        return "EA"
    return UNECE_REC20_UOM_MAP.get(code, code)


def _resolve_pdf_obj(obj: Any) -> Any:
    while hasattr(obj, "resolve"):
        obj = obj.resolve()
    return obj


def _collect_embedded_files_from_tree(node: Any, out: List[Tuple[str, bytes]]) -> None:
    node = _resolve_pdf_obj(node)
    if not isinstance(node, dict):
        return
    names_arr = _resolve_pdf_obj(node.get("Names"))
    if isinstance(names_arr, list):
        for i in range(0, len(names_arr) - 1, 2):
            fname_raw = _resolve_pdf_obj(names_arr[i])
            filespec = _resolve_pdf_obj(names_arr[i + 1])
            fname = fname_raw.decode("utf-8", "replace") if isinstance(fname_raw, bytes) else str(fname_raw)
            if isinstance(filespec, dict):
                ef = _resolve_pdf_obj(filespec.get("EF"))
                if isinstance(ef, dict):
                    stream = _resolve_pdf_obj(ef.get("F") or ef.get("UF"))
                    if stream is not None and hasattr(stream, "get_data"):
                        out.append((fname, stream.get_data()))
    kids = _resolve_pdf_obj(node.get("Kids"))
    if isinstance(kids, list):
        for kid in kids:
            _collect_embedded_files_from_tree(kid, out)


def extract_embedded_xml_attachments(source: str | Path | bytes | BinaryIO) -> List[Tuple[str, bytes]]:
    """Extract embedded XML attachments from a PDF/A-3 document without external tools."""
    try:
        import pdfplumber
    except ImportError:
        return []

    stream: Any
    if isinstance(source, bytes):
        stream = BytesIO(source)
    else:
        stream = source
        if hasattr(stream, "seek"):
            stream.seek(0)

    attachments: List[Tuple[str, bytes]] = []
    seen_names: set[str] = set()
    try:
        with pdfplumber.open(stream) as pdf:
            catalog = _resolve_pdf_obj(getattr(pdf.doc, "catalog", {}))
            if not isinstance(catalog, dict):
                return []

            names = _resolve_pdf_obj(catalog.get("Names"))
            if isinstance(names, dict) and "EmbeddedFiles" in names:
                raw_items: List[Tuple[str, bytes]] = []
                _collect_embedded_files_from_tree(names["EmbeddedFiles"], raw_items)
                for fname, data in raw_items:
                    if fname.lower().endswith(".xml") and fname not in seen_names:
                        seen_names.add(fname)
                        attachments.append((fname, data))

            af = _resolve_pdf_obj(catalog.get("AF"))
            if isinstance(af, list):
                for entry in af:
                    filespec = _resolve_pdf_obj(entry)
                    if not isinstance(filespec, dict):
                        continue
                    fname_raw = _resolve_pdf_obj(filespec.get("UF") or filespec.get("F") or "")
                    fname = fname_raw.decode("utf-8", "replace") if isinstance(fname_raw, bytes) else str(fname_raw)
                    if not fname.lower().endswith(".xml") or fname in seen_names:
                        continue
                    ef = _resolve_pdf_obj(filespec.get("EF"))
                    if isinstance(ef, dict):
                        f_stream = _resolve_pdf_obj(ef.get("F") or ef.get("UF"))
                        if f_stream is not None and hasattr(f_stream, "get_data"):
                            seen_names.add(fname)
                            attachments.append((fname, f_stream.get_data()))
    except Exception:
        return []
    return attachments


def _parse_cii_invoice(root: ET.Element, attachment_name: str) -> Tuple[pd.DataFrame, Dict[str, ExtractedFieldProvenance], List[str], Dict[str, Any]]:
    """Parse UN/CEFACT CrossIndustryInvoice (v2/Factur-X) and CrossIndustryDocument (ZUGFeRD v1)."""
    warnings: List[str] = []
    headers: Dict[str, ExtractedFieldProvenance] = {}

    exch_doc = _find_child(root, "ExchangedDocument", "HeaderExchangedDocument")
    inv_no = _find_descendant_text(exch_doc, ("ID",))
    type_code = _find_descendant_text(exch_doc, ("TypeCode",))
    issue_dt_str = _find_descendant_text(exch_doc, ("IssueDateTime", "DateTimeString"))
    issue_dt = _format_yyyymmdd_or_iso(issue_dt_str)

    tx = _find_child(root, "SupplyChainTradeTransaction", "SpecifiedSupplyChainTradeTransaction")
    hdr_agree = _find_child(tx, "ApplicableHeaderTradeAgreement", "ApplicableSupplyChainTradeAgreement")
    hdr_settle = _find_child(tx, "ApplicableHeaderTradeSettlement", "ApplicableSupplyChainTradeSettlement")
    hdr_deliv = _find_child(tx, "ApplicableHeaderTradeDelivery", "ApplicableSupplyChainTradeDelivery")

    po_ref = _find_descendant_text(hdr_agree, ("BuyerOrderReferencedDocument", "IssuerAssignedID")) or _find_descendant_text(
        hdr_agree, ("BuyerOrderReferencedDocument", "ID")
    )
    seller = _find_child(hdr_agree, "SellerTradeParty")
    seller_id = _find_descendant_text(seller, ("ID",)) or _find_descendant_text(seller, ("GlobalID",))
    seller_name = _find_descendant_text(seller, ("Name",))
    currency = _find_descendant_text(hdr_settle, ("InvoiceCurrencyCode",))
    asn_ref = _find_descendant_text(hdr_deliv, ("DespatchAdviceReferencedDocument", "IssuerAssignedID")) or _find_descendant_text(
        hdr_deliv, ("DespatchAdviceReferencedDocument", "ID")
    )

    monetary = _find_child(
        hdr_settle,
        "SpecifiedTradeSettlementHeaderMonetarySummation",
        "SpecifiedTradeSettlementMonetarySummation",
    )
    grand_total = (
        _find_descendant_text(monetary, ("GrandTotalAmount",))
        or _find_descendant_text(monetary, ("DuePayableAmount",))
        or _find_descendant_text(monetary, ("TaxBasisTotalAmount",))
    )
    due_payable = _find_descendant_text(monetary, ("DuePayableAmount",))
    tax_basis_total = _find_descendant_text(monetary, ("TaxBasisTotalAmount",))

    def _add_hdr(key: str, val: str, label: str) -> None:
        if val:
            headers[key] = ExtractedFieldProvenance(
                field_name=key,
                value=val,
                source_label=label,
                page=1,
                confidence=1.0,
                method=f"einvoice_xml:{attachment_name}",
                raw_snippet=val,
            )

    _add_hdr("invoice_number", inv_no, "CII ExchangedDocument/ID")
    _add_hdr("invoice_date", issue_dt, "CII IssueDateTime")
    _add_hdr("po_number_ref", po_ref, "CII BuyerOrderReferencedDocument/ID")
    _add_hdr("supplier_id", seller_id, "CII SellerTradeParty/ID")
    _add_hdr("supplier_name", seller_name, "CII SellerTradeParty/Name")
    _add_hdr("currency_code", currency.upper() if currency else "", "CII InvoiceCurrencyCode")
    _add_hdr("asn_number", asn_ref, "CII DespatchAdviceReferencedDocument")
    _add_hdr("grand_total", grand_total, "CII GrandTotalAmount")

    sign_mult = -1.0 if type_code == "381" else 1.0

    rows: List[Dict[str, str]] = []
    line_items = _find_children(tx, "IncludedSupplyChainTradeLineItem")
    for idx, item in enumerate(line_items):
        line_doc = _find_child(item, "AssociatedDocumentLineDocument")
        line_id = _find_descendant_text(line_doc, ("LineID",)) or str(idx + 1)

        prod = _find_child(item, "SpecifiedTradeProduct")
        seller_sku = _find_descendant_text(prod, ("SellerAssignedID",))
        buyer_sku = _find_descendant_text(prod, ("BuyerAssignedID",))
        global_sku = _find_descendant_text(prod, ("GlobalID",))
        prod_name = _find_descendant_text(prod, ("Name",))
        raw_sku = seller_sku or buyer_sku or global_sku or prod_name or f"LINE-{line_id}"

        agree = _find_child(item, "SpecifiedLineTradeAgreement", "SpecifiedSupplyChainTradeAgreement")
        line_po = (
            _find_descendant_text(agree, ("BuyerOrderReferencedDocument", "IssuerAssignedID"))
            or _find_descendant_text(agree, ("BuyerOrderReferencedDocument", "ID"))
            or po_ref
        )
        line_po_line = _find_descendant_text(agree, ("BuyerOrderReferencedDocument", "LineID")) or "1"
        net_price_node = _find_child(agree, "NetPriceProductTradePrice")
        gross_price_node = _find_child(agree, "GrossPriceProductTradePrice")
        price_node = net_price_node if net_price_node is not None else gross_price_node
        raw_price = _find_descendant_text(price_node, ("ChargeAmount",)) or "0"
        basis_el = _find_child(price_node, "BasisQuantity")
        basis_qty = float((basis_el.text or "1").strip()) if (basis_el is not None and (basis_el.text or "").strip()) else 1.0
        try:
            unit_price_val = (float(raw_price) / basis_qty) if basis_qty > 0 else float(raw_price)
        except ValueError:
            unit_price_val = 0.0

        deliv = _find_child(item, "SpecifiedLineTradeDelivery", "SpecifiedSupplyChainTradeDelivery")
        qty_el = _find_child(deliv, "BilledQuantity")
        raw_qty = (qty_el.text or "").strip() if qty_el is not None else "0"
        raw_uom = qty_el.attrib.get("unitCode", "C62") if qty_el is not None else "C62"
        line_grn = (
            _find_descendant_text(deliv, ("DespatchAdviceReferencedDocument", "IssuerAssignedID"))
            or _find_descendant_text(deliv, ("DespatchAdviceReferencedDocument", "ID"))
            or asn_ref
        )

        settle = _find_child(item, "SpecifiedLineTradeSettlement", "SpecifiedSupplyChainTradeSettlement")
        line_sum = _find_child(
            settle,
            "SpecifiedTradeSettlementLineMonetarySummation",
            "SpecifiedTradeSettlementMonetarySummation",
        )
        line_total = _find_descendant_text(line_sum, ("LineTotalAmount",))
        try:
            qty_num = float(raw_qty) * sign_mult if raw_qty else 0.0
        except ValueError:
            qty_num = 0.0
        try:
            amt_num = float(line_total) * sign_mult if line_total else round(qty_num * unit_price_val, 2)
        except ValueError:
            amt_num = round(qty_num * unit_price_val, 2)
        if unit_price_val == 0.0 and qty_num != 0.0 and amt_num != 0.0:
            unit_price_val = round(abs(amt_num / qty_num), 4)

        rows.append(
            {
                "invoice_line_id": f"{inv_no or 'XML'}-L{idx + 1}",
                "invoice_number": inv_no,
                "invoice_date": issue_dt,
                "supplier_id": seller_id or seller_name or "UNSPECIFIED",
                "po_number_ref": line_po,
                "po_line_number_ref": line_po_line if line_po_line.isdigit() else "1",
                "grn_number_ref": line_grn,
                "raw_supplier_sku": raw_sku,
                "description": prod_name,
                "billed_qty": f"{qty_num:g}",
                "billed_uom": _map_unece_uom(raw_uom),
                "billed_unit_price": f"{round(unit_price_val, 4):g}",
                "billed_line_amount": f"{round(amt_num, 2):g}",
            }
        )

    if not rows:
        # Factur-X MINIMUM / BASIC WL profiles have header monetary totals without line items.
        amt_str = tax_basis_total or grand_total or "0"
        rows.append(
            {
                "invoice_line_id": f"{inv_no or 'XML'}-SUMMARY",
                "invoice_number": inv_no,
                "invoice_date": issue_dt,
                "supplier_id": seller_id or seller_name or "UNSPECIFIED",
                "po_number_ref": po_ref,
                "po_line_number_ref": "1",
                "grn_number_ref": asn_ref,
                "raw_supplier_sku": "SUMMARY",
                "description": "Header-only invoice summary (MINIMUM / BASIC WL profile)",
                "billed_qty": "1",
                "billed_uom": "EA",
                "billed_unit_price": amt_str,
                "billed_line_amount": amt_str,
            }
        )
        warnings.append(
            f"SUMMARY_ONLY_DOCUMENT: Embedded XML '{attachment_name}' has no line items (header summary emitted)."
        )

    meta = {
        "line_count": len(rows),
        "net_total_xml": float(tax_basis_total) if tax_basis_total else None,
        "grand_total_xml": float(grand_total) if grand_total else None,
        "due_payable_xml": float(due_payable) if due_payable else None,
        "currency": currency.upper() if currency else "",
    }
    return pd.DataFrame(rows, dtype=str), headers, warnings, meta


def _parse_ubl_invoice(root: ET.Element, attachment_name: str) -> Tuple[pd.DataFrame, Dict[str, ExtractedFieldProvenance], List[str], Dict[str, Any]]:
    """Parse OASIS UBL 2.1 Invoice / CreditNote XML."""
    warnings: List[str] = []
    headers: Dict[str, ExtractedFieldProvenance] = {}

    is_credit = _local_tag(root.tag) == "CreditNote"
    sign_mult = -1.0 if is_credit else 1.0

    inv_no = _find_descendant_text(root, ("ID",))
    issue_dt = _format_yyyymmdd_or_iso(_find_descendant_text(root, ("IssueDate",)))
    po_ref = _find_descendant_text(root, ("OrderReference", "ID"))
    asn_ref = _find_descendant_text(root, ("DespatchDocumentReference", "ID"))
    currency = _find_descendant_text(root, ("DocumentCurrencyCode",))

    supplier_party = _find_child(_find_child(root, "AccountingSupplierParty"), "Party")
    seller_id = _find_descendant_text(supplier_party, ("PartyIdentification", "ID")) or _find_descendant_text(
        supplier_party, ("EndpointID",)
    )
    seller_name = _find_descendant_text(supplier_party, ("PartyLegalEntity", "RegistrationName")) or _find_descendant_text(
        supplier_party, ("PartyName", "Name")
    )

    monetary = _find_child(root, "LegalMonetaryTotal")
    tax_excl = _find_descendant_text(monetary, ("TaxExclusiveAmount",))
    grand_total = _find_descendant_text(monetary, ("PayableAmount",)) or _find_descendant_text(monetary, ("TaxInclusiveAmount",))

    for key, val, label in (
        ("invoice_number", inv_no, "UBL ID"),
        ("invoice_date", issue_dt, "UBL IssueDate"),
        ("po_number_ref", po_ref, "UBL OrderReference/ID"),
        ("supplier_id", seller_id, "UBL AccountingSupplierParty/ID"),
        ("supplier_name", seller_name, "UBL PartyName"),
        ("currency_code", currency.upper() if currency else "", "UBL DocumentCurrencyCode"),
        ("asn_number", asn_ref, "UBL DespatchDocumentReference/ID"),
        ("grand_total", grand_total, "UBL PayableAmount"),
    ):
        if val:
            headers[key] = ExtractedFieldProvenance(
                field_name=key,
                value=val,
                source_label=label,
                page=1,
                confidence=1.0,
                method=f"einvoice_xml:{attachment_name}",
                raw_snippet=val,
            )

    line_tag = "CreditNoteLine" if is_credit else "InvoiceLine"
    qty_tag = "CreditedQuantity" if is_credit else "InvoicedQuantity"

    rows: List[Dict[str, str]] = []
    for idx, line in enumerate(_find_children(root, line_tag)):
        line_id = _find_descendant_text(line, ("ID",)) or str(idx + 1)
        qty_el = _find_child(line, qty_tag)
        raw_qty = (qty_el.text or "").strip() if qty_el is not None else "0"
        raw_uom = qty_el.attrib.get("unitCode", "C62") if qty_el is not None else "C62"
        line_amt_raw = _find_descendant_text(line, ("LineExtensionAmount",))
        line_po = _find_descendant_text(line, ("OrderLineReference", "OrderReference", "ID")) or po_ref
        line_po_line = _find_descendant_text(line, ("OrderLineReference", "LineID")) or "1"

        item_el = _find_child(line, "Item")
        seller_sku = _find_descendant_text(item_el, ("SellersItemIdentification", "ID"))
        buyer_sku = _find_descendant_text(item_el, ("BuyersItemIdentification", "ID"))
        std_sku = _find_descendant_text(item_el, ("StandardItemIdentification", "ID"))
        item_name = _find_descendant_text(item_el, ("Name",))
        raw_sku = seller_sku or buyer_sku or std_sku or item_name or f"LINE-{line_id}"

        price_el = _find_child(line, "Price")
        raw_price = _find_descendant_text(price_el, ("PriceAmount",)) or "0"
        base_qty_txt = _find_descendant_text(price_el, ("BaseQuantity",))
        basis_qty = float(base_qty_txt) if base_qty_txt else 1.0
        try:
            unit_price_val = (float(raw_price) / basis_qty) if basis_qty > 0 else float(raw_price)
        except ValueError:
            unit_price_val = 0.0
        try:
            qty_num = float(raw_qty) * sign_mult if raw_qty else 0.0
        except ValueError:
            qty_num = 0.0
        try:
            amt_num = float(line_amt_raw) * sign_mult if line_amt_raw else round(qty_num * unit_price_val, 2)
        except ValueError:
            amt_num = round(qty_num * unit_price_val, 2)

        rows.append(
            {
                "invoice_line_id": f"{inv_no or 'UBL'}-L{idx + 1}",
                "invoice_number": inv_no,
                "invoice_date": issue_dt,
                "supplier_id": seller_id or seller_name or "UNSPECIFIED",
                "po_number_ref": line_po,
                "po_line_number_ref": line_po_line if line_po_line.isdigit() else "1",
                "grn_number_ref": asn_ref,
                "raw_supplier_sku": raw_sku,
                "description": item_name,
                "billed_qty": f"{qty_num:g}",
                "billed_uom": _map_unece_uom(raw_uom),
                "billed_unit_price": f"{round(unit_price_val, 4):g}",
                "billed_line_amount": f"{round(amt_num, 2):g}",
            }
        )

    meta = {
        "line_count": len(rows),
        "net_total_xml": float(tax_excl) if tax_excl else None,
        "grand_total_xml": float(grand_total) if grand_total else None,
        "currency": currency.upper() if currency else "",
    }
    return pd.DataFrame(rows, dtype=str), headers, warnings, meta


def parse_einvoice_xml_bytes(
    xml_bytes: bytes,
    attachment_name: str = "einvoice.xml",
) -> Tuple[pd.DataFrame, Dict[str, ExtractedFieldProvenance], List[str], Dict[str, Any]]:
    """Safely parse standalone or embedded CII/UBL XML invoice bytes."""
    _validate_xml_safety(xml_bytes)
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"Malformed e-invoice XML '{attachment_name}': {exc}") from exc

    root_tag = _local_tag(root.tag)
    if root_tag in {"CrossIndustryInvoice", "CrossIndustryDocument"}:
        return _parse_cii_invoice(root, attachment_name)
    if root_tag in {"Invoice", "CreditNote"}:
        return _parse_ubl_invoice(root, attachment_name)
    raise ValueError(f"Unsupported XML invoice root element '{root_tag}' in '{attachment_name}'.")


def extract_einvoice_from_pdf(
    source: str | Path | bytes | BinaryIO,
) -> Optional[Tuple[str, pd.DataFrame, Dict[str, ExtractedFieldProvenance], List[str], Dict[str, Any]]]:
    """Find and parse the first valid embedded ZUGFeRD/Factur-X/UBL XML inside a PDF."""
    attachments = extract_embedded_xml_attachments(source)
    if not attachments:
        return None

    # Prefer canonical Factur-X/ZUGFeRD/XRechnung XML payloads when multiple XMLs exist.
    priority = ("factur-x.xml", "zugferd-invoice.xml", "xrechnung.xml")
    ordered = sorted(
        attachments,
        key=lambda item: (
            0 if item[0].lower() in priority else 1,
            priority.index(item[0].lower()) if item[0].lower() in priority else 99,
            item[0].lower(),
        ),
    )

    last_err: Optional[str] = None
    for fname, raw in ordered:
        try:
            df, headers, warnings, meta = parse_einvoice_xml_bytes(raw, attachment_name=fname)
            if len(df) > 0:
                return fname, df, headers, warnings, meta
        except ValueError as exc:
            last_err = str(exc)
            if "XXE" in last_err:
                raise
            continue
    if last_err:
        raise ValueError(last_err)
    return None
