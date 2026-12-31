"""Structured document intake models, header KV extraction, and deterministic field splitters."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd


@dataclass(frozen=True)
class LayoutWord:
    """Single word or OCR token with page coordinates and recognition confidence."""

    text: str
    x0: float
    top: float
    x1: float
    bottom: float
    page: int = 1
    confidence: float = 1.0


@dataclass
class ExtractedFieldProvenance:
    """Document-level field extracted from outside the line-item table."""

    field_name: str
    value: str
    source_label: str = ""
    page: int = 1
    confidence: float = 1.0
    method: str = "header_regex"
    raw_snippet: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "field_name": self.field_name,
            "value": self.value,
            "source_label": self.source_label,
            "page": self.page,
            "confidence": round(float(self.confidence), 3),
            "method": self.method,
            "raw_snippet": self.raw_snippet[:120],
        }


@dataclass
class ExtractedTableCandidate:
    """One extracted table candidate from a PDF, XML payload, or OCR image."""

    table_index: int
    pages: List[int]
    score: float
    columns: List[str]
    dataframe: pd.DataFrame
    extraction_method: str
    header_confidence: float = 1.0
    cell_confidences: Optional[List[float]] = None

    def summary_dict(self) -> Dict[str, Any]:
        return {
            "table_index": self.table_index,
            "pages": sorted(set(self.pages)) if self.pages else [1],
            "score": round(float(self.score), 2),
            "row_count": int(len(self.dataframe)),
            "columns": list(self.columns),
            "extraction_method": self.extraction_method,
            "header_confidence": round(float(self.header_confidence), 3),
        }


@dataclass
class DocumentExtractionResult:
    """Full structured extraction output for any uploaded file before table validation."""

    filename: str
    media_kind: str
    extraction_method: str
    primary_df: pd.DataFrame
    candidate_tables: List[ExtractedTableCandidate] = field(default_factory=list)
    header_fields: Dict[str, ExtractedFieldProvenance] = field(default_factory=dict)
    suggested_table: str = "SUPPLIER_INVOICES"
    table_scores: Dict[str, float] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    overall_confidence: float = 1.0
    xml_visual_discrepancies: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Deterministic Qty+UOM & Price-Basis Splitters (never fabricate numbers)
# ---------------------------------------------------------------------------

_QTY_UOM_RE = re.compile(
    r"^\s*([+-]?\d[\d\s.,']*)\s*([A-Za-z][A-Za-z0-9_()./\-]{0,20})\s*$"
)
_UNIT_PAREN_STRIP_RE = re.compile(r"\(S\)$", re.IGNORECASE)
_PRICE_BASIS_RE = re.compile(
    r"(?:\b(?:per|pro|je)\s+|(?<![0-9])/\s*)(\d[\d.,']*)\s*([A-Za-z]{1,12})?\b",
    re.IGNORECASE,
)


def split_qty_and_uom(raw_text: Any) -> Tuple[str, Optional[str]]:
    """Split compound quantity+unit cells like '20 Stk', '5Unit(s)', or '24.150 kg'.

    Returns (qty_str, uom_str_or_None). Non-numeric words such as 'Pauschal' are
    returned verbatim with uom=None so downstream validation surfaces them cleanly.
    """
    if raw_text is None:
        return "", None
    text = str(raw_text).strip()
    if not text:
        return "", None

    m = _QTY_UOM_RE.match(text)
    if not m:
        return text, None

    qty_part = m.group(1).strip()
    if not any(ch.isdigit() for ch in qty_part):
        return text, None

    uom_raw = m.group(2).strip()
    # Guard against trailing currency tokens accidentally parsed as UOMs.
    if uom_raw.upper() in {"EUR", "USD", "INR", "GBP", "CHF", "JPY", "AUD", "CAD", "DEM", "RS"}:
        return text, None

    uom_clean = _UNIT_PAREN_STRIP_RE.sub("", uom_raw).rstrip(".").strip().upper()
    if not uom_clean or not any(ch.isalpha() for ch in uom_clean):
        return text, None
    return qty_part, uom_clean


def extract_price_basis_divisor(text: Any) -> float:
    """Detect denominator basis like 'per 1000 kg' or '/ 100' inside a price cell."""
    if text is None:
        return 1.0
    s = str(text)
    m = _PRICE_BASIS_RE.search(s)
    if not m:
        return 1.0
    raw_num = m.group(1).replace(".", "").replace(",", "").replace("'", "")
    if not raw_num.isdigit():
        return 1.0
    val = float(raw_num)
    return val if val in {10.0, 100.0, 1000.0, 10000.0} else 1.0


# ---------------------------------------------------------------------------
# Multilingual Document Header Key-Value Extraction (Deterministic Regex)
# ---------------------------------------------------------------------------

_INVOICE_NO_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "Rechnungsnummer / Invoice No",
        re.compile(
            r"(?:Rechnungsnummer|Rechnungs[-\s]*Nr\.?|Invoice\s*(?:No\.?|Number|#)|"
            r"Bill\s*(?:No\.?|Number|#)|Facture\s*(?:N[°o]\.?|#)|"
            r"Beleg[-\s]*Nr\.?|Belegnummer|Tax\s*Invoice\s*No\.?)"
            r"\s*[:#]?\s*([A-Z0-9][A-Z0-9\-/_.]{1,36})",
            re.IGNORECASE,
        ),
    ),
    (
        "Document Heading Nr",
        re.compile(
            r"(?:Handelsrechnung|Schlussrechnung(?:\s+Bau)?|Baurechnung|Mietrechnung|"
            r"Gutschrift(?:\s*\([^)]+\))?|Rechnungskorrektur|Rechnung\s+des\s+Versicherers|"
            r"Buchungshilfe(?:\s*-\s*KEINE\s+Rechnung)?|Rechnung|Facture|Avoir|Tax\s+Invoice|Invoice)"
            r"(?:\s*\(\d+\))?\s*(?:Nr\.?|No\.?|#)\s*([A-Z0-9][A-Z0-9\-/_.]{1,36})",
            re.IGNORECASE,
        ),
    ),
    (
        "Rechnung / Facture Inline",
        re.compile(
            r"^\s*(?:Rechnung|Facture|Avoir|Invoice|Tax\s+Invoice|Bill)\s+([A-Z]{0,5}\-?\d[A-Z0-9\-/_.]{1,32})\b",
            re.IGNORECASE | re.MULTILINE,
        ),
    ),
    (
        "Payment Reference Fallback",
        re.compile(
            r"(?:Zahlungsreferenz|Referenz\s*\([^)]*\))\s*[:#]?\s*(?:Rechnung\s+)?([A-Z0-9][A-Z0-9\-/_.]{2,32})",
            re.IGNORECASE,
        ),
    ),
)

_INVOICE_DATE_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "Rechnungsdatum / Invoice Date",
        re.compile(
            r"(?:Rechnungsdatum|Invoice\s*Date|Bill\s*Date|Date\s*de\s*facture|"
            r"Beleg[-\s]*Datum|Belegdatum|Dated?)\s*[:#]?\s*"
            r"(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{1,2}\.?\s+[A-Za-zäöüÄÖÜéèê]+\s+\d{4})",
            re.IGNORECASE,
        ),
    ),
    (
        "Header vom / issued at Date",
        re.compile(
            r"(?:Nr\.?|No\.?|#)\s*[A-Z0-9\-/_.]{1,36}\s+(?:vom|von|issued\s+at|dated)\s+"
            r"(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4})",
            re.IGNORECASE,
        ),
    ),
    (
        "Datum Label",
        re.compile(
            r"^\s*Datum\s*[:#]?\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4})\b",
            re.IGNORECASE | re.MULTILINE,
        ),
    ),
)

_PO_NO_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "Bestellung / PO Number",
        re.compile(
            r"(?:Purchase\s*Order\s*(?:No\.?|Number|#)?|P\.?\s*O\.?\s*(?:No\.?|Number|Ref\.?|#)|"
            r"Order\s*(?:Ref(?:erence)?|No\.?|Number|#)|Your\s*order|Ihre\s*Bestellung|"
            r"Bestell[-\s]*Nr\.?|Bestellnummer|Bestellung|Votre\s*r[ée]f[ée]rence|"
            r"Auftrag(?:-Nr(?:-Lief)?)?|Buyer\s*Order\s*No\.?)"
            r"\s*[:#]?\s*([A-Z0-9][A-Z0-9\-/_]{1,32})",
            re.IGNORECASE,
        ),
    ),
    (
        "Gemäß Bestellung Nr",
        re.compile(
            r"Bestellung\s+(?:Nr\.?|No\.?)\s*([A-Z0-9][A-Z0-9\-/_]{1,32})",
            re.IGNORECASE,
        ),
    ),
)

_ASN_NO_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "Delivery Note / ASN",
        re.compile(
            r"(?:Lieferschein[-\s]*Nr\.?|Lieferscheinnr\.?(?:/-datum)?|Lieferavis|"
            r"Dispatch\s*(?:No\.?|Number)|Challan\s*(?:No\.?|Number)|Delivery\s*Note\s*(?:No\.?|#)|"
            r"ASN\s*(?:No\.?|Number|#)?|Waybill\s*(?:No\.?)?)"
            r"\s*[:#]?\s*([A-Z0-9][A-Z0-9\-/_]{1,32})",
            re.IGNORECASE,
        ),
    ),
)

_SUPPLIER_ID_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "Lieferantennr / Vendor Code",
        re.compile(
            r"(?:Lieferantennr\.?|Lief[-\s]*Nr\.?|Vendor\s*(?:ID|Code|No\.?)|"
            r"Supplier\s*(?:ID|Code|No\.?)|GSTIN(?:/UIN)?)"
            r"\s*[:#]?\s*([A-Z0-9][A-Z0-9\-/_]{1,28})",
            re.IGNORECASE,
        ),
    ),
)

_CURRENCY_PATTERN = re.compile(
    r"(?:Rechnungsw[äa]hrung|W[äa]hrung|Betr[äa]ge\s+in|Currency)\s*[:#]?\s*([A-Z]{3})\b",
    re.IGNORECASE,
)

_GRAND_TOTAL_PATTERN = re.compile(
    r"(?:Gesamtsumme|Gesamtbetrag|Rechnungsbetrag|Rechnungssumme\s*Brutto(?:\s*\([^)]+\))?|"
    r"Zahlbetrag|Due\s*payable|Grand\s*Total|Total\s*TTC|Total\s*Amount(?:\s*\([A-Z]{3}\))?|"
    r"Rechnungsbeitrag)\s*[:#]?\s*(?:[A-Z]{3}\s*)?([+-]?\d[\d\s.,']*\d|\d)",
    re.IGNORECASE,
)

_BAD_CAPTURED_WORDS = frozenset(
    {
        "VOM",
        "VON",
        "DATE",
        "DATED",
        "NR",
        "NO",
        "NUMBER",
        "EUR",
        "USD",
        "INR",
        "GBP",
        "PAGE",
        "SEITE",
        "ORIGINAL",
        "COPY",
        "RECHNUNG",
        "FACTURE",
        "INVOICE",
        "BESTELLUNG",
    }
)


def _first_valid_match(
    text: str,
    patterns: Tuple[Tuple[str, re.Pattern[str]], ...],
    *,
    method: str = "header_regex",
    confidence: float = 0.92,
) -> Optional[ExtractedFieldProvenance]:
    for label, pat in patterns:
        for m in pat.finditer(text):
            val = m.group(1).strip().rstrip(".,;:")
            if not val or val.upper() in _BAD_CAPTURED_WORDS:
                continue
            if len(val) < 2:
                continue
            return ExtractedFieldProvenance(
                field_name="",
                value=val,
                source_label=label,
                page=1,
                confidence=confidence,
                method=method,
                raw_snippet=m.group(0).strip(),
            )
    return None


def _normalize_tight_text(text: str) -> str:
    """Repair tight-kerning glued tokens and bold single-digit splits around header labels."""
    out = re.sub(r"([A-Za-zäöüÄÖÜß]):([A-Za-z0-9])", r"\1: \2", text)
    out = re.sub(r"(Nr\.?)(\d)", r"\1 \2", out)
    out = re.sub(r"(\d)(vom)(\d)", r"\1 \2 \3", out, flags=re.IGNORECASE)
    # Repair bold-font single-char kerning splits like "Nr. 4 71102" or "vom 0 5.03.2018"
    out = re.sub(r"\b(Nr\.?|No\.?|#)\s+([A-Z0-9])\s+(\d{2,}[A-Z0-9\-/]*)", r"\1 \2\3", out, flags=re.IGNORECASE)
    out = re.sub(r"\b(vom|von)\s+(\d)\s+(\d\.\d{2}\.\d{4})", r"\1 \2\3", out, flags=re.IGNORECASE)
    return out


def extract_header_metadata(
    pages_text: Sequence[Tuple[int, str]],
    default_confidence: float = 0.92,
) -> Dict[str, ExtractedFieldProvenance]:
    """Extract document-level header metadata (invoice#, date, PO#, supplier, currency, total)."""
    if not pages_text:
        return {}

    # Prefer page 1 for header blocks, falling back to full document if needed.
    first_page_num, first_raw = pages_text[0]
    joined = "\n".join(txt for _, txt in pages_text if txt)
    search_texts = [
        (first_page_num, _normalize_tight_text(first_raw)),
        (first_page_num, _normalize_tight_text(joined)),
    ]

    extracted: Dict[str, ExtractedFieldProvenance] = {}

    def _capture(field_key: str, patterns: Tuple[Tuple[str, re.Pattern[str]], ...]) -> None:
        for pg_num, txt in search_texts:
            hit = _first_valid_match(txt, patterns, confidence=default_confidence)
            if hit is not None:
                hit.field_name = field_key
                hit.page = pg_num
                extracted[field_key] = hit
                return

    _capture("invoice_number", _INVOICE_NO_PATTERNS)
    _capture("invoice_date", _INVOICE_DATE_PATTERNS)
    _capture("po_number_ref", _PO_NO_PATTERNS)
    _capture("asn_number", _ASN_NO_PATTERNS)
    _capture("supplier_id", _SUPPLIER_ID_PATTERNS)

    # Handle structured seller block ("Verkäufer:\nNummer: 549910\nName: Lieferant GmbH")
    for pg_num, txt in search_texts:
        if "supplier_id" not in extracted:
            m_seller_num = re.search(
                r"Verk[äa]ufer\b.*?(?:Nummer|No\.?)\s*[:#]?\s*([A-Z0-9\-_/]{2,24})",
                txt,
                re.IGNORECASE | re.DOTALL,
            )
            if m_seller_num:
                extracted["supplier_id"] = ExtractedFieldProvenance(
                    field_name="supplier_id",
                    value=m_seller_num.group(1).strip(),
                    source_label="Verkäufer Nummer",
                    page=pg_num,
                    confidence=default_confidence,
                    raw_snippet=m_seller_num.group(0)[:120].replace("\n", " "),
                )
        m_seller_name = re.search(
            r"Verk[äa]ufer\b.*?Name\s*[:#]?\s*([^\n]{2,80})",
            txt,
            re.IGNORECASE | re.DOTALL,
        )
        if m_seller_name and "supplier_name" not in extracted:
            extracted["supplier_name"] = ExtractedFieldProvenance(
                field_name="supplier_name",
                value=m_seller_name.group(1).strip(),
                source_label="Verkäufer Name",
                page=pg_num,
                confidence=default_confidence,
                raw_snippet=m_seller_name.group(0)[:120].replace("\n", " "),
            )

        m_curr = _CURRENCY_PATTERN.search(txt)
        if m_curr and "currency_code" not in extracted:
            extracted["currency_code"] = ExtractedFieldProvenance(
                field_name="currency_code",
                value=m_curr.group(1).upper(),
                source_label="Document Currency",
                page=pg_num,
                confidence=default_confidence,
                raw_snippet=m_curr.group(0),
            )

        m_tot = _GRAND_TOTAL_PATTERN.search(txt)
        if m_tot and "grand_total" not in extracted:
            extracted["grand_total"] = ExtractedFieldProvenance(
                field_name="grand_total",
                value=m_tot.group(1).strip(),
                source_label="Document Grand Total",
                page=pg_num,
                confidence=default_confidence,
                raw_snippet=m_tot.group(0),
            )

    return extracted


# ---------------------------------------------------------------------------
# Auto-Classification Across Tonoplast Canonical Tables
# ---------------------------------------------------------------------------

_DOC_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "SUPPLIER_INVOICES": (
        "invoice",
        "tax invoice",
        "bill no",
        "rechnung",
        "handelsrechnung",
        "schlussrechnung",
        "gutschrift",
        "facture",
        "avoir",
        "gstin",
        "ust-id",
        "mwst",
        "tva",
        "nettobetrag",
        "gesamtbetrag",
        "payment due",
    ),
    "ASN_LINES_RAW": (
        "advance shipping",
        "dispatch",
        "delivery challan",
        "challan",
        "packing slip",
        "packing list",
        "lieferschein",
        "lieferavis",
        "lorry",
        "vehicle",
        "lr no",
        "waybill",
        "e-way",
    ),
    "PURCHASE_ORDER_LINES": (
        "purchase order",
        "quotation",
        "quote",
        "rfq",
        "proforma",
        "pro-forma",
        "bestellung",
        "validity",
        "moq",
        "lead time",
    ),
    "WAREHOUSE_INVENTORY_LEDGER": (
        "stock summary",
        "cycle count",
        "inventory",
        "on hand",
        "unrestricted",
        "bin",
        "storage location",
        "quarantine",
    ),
    "ITEM_MASTER": (
        "item master",
        "part master",
        "material master",
        "standard cost",
        "safety stock",
        "base uom",
    ),
}


def classify_document_table(
    df: pd.DataFrame,
    header_fields: Dict[str, ExtractedFieldProvenance] | None = None,
    doc_text: str = "",
) -> Tuple[str, Dict[str, float]]:
    """Rank canonical target tables deterministically from column matches and doc signals."""
    from tonoplast.ingestion.loader import TABLE_SCHEMAS, suggest_column_mapping

    scores: Dict[str, float] = {}
    lower_text = (doc_text or "").lower()
    headers_found = header_fields or {}

    for tbl, spec in TABLE_SCHEMAS.items():
        score = 0.0
        if df is not None and len(df.columns) > 0:
            suggested = suggest_column_mapping(df, tbl)
            req = set(spec["required"])
            matched_req = len(req.intersection(suggested.keys()))
            matched_total = len(suggested)
            score += (matched_req / max(1, len(req))) * 60.0
            score += min(20.0, matched_total * 3.0)

        for kw in _DOC_KEYWORDS.get(tbl, ()):
            if kw in lower_text:
                score += 6.0

        if tbl == "SUPPLIER_INVOICES":
            if "invoice_number" in headers_found:
                score += 18.0
            if "invoice_date" in headers_found:
                score += 8.0
            if "grand_total" in headers_found:
                score += 8.0
        elif tbl == "ASN_LINES_RAW":
            if "asn_number" in headers_found:
                score += 18.0
        elif tbl == "PURCHASE_ORDER_LINES":
            if "po_number_ref" in headers_found and "invoice_number" not in headers_found:
                score += 14.0

        scores[tbl] = round(score, 2)

    best = max(scores.items(), key=lambda kv: kv[1])[0] if scores else "SUPPLIER_INVOICES"
    return best, dict(sorted(scores.items(), key=lambda kv: kv[1], reverse=True))


def promote_header_metadata_to_df(
    df: pd.DataFrame,
    target_table: str,
    header_fields: Dict[str, ExtractedFieldProvenance],
    explicit_mapping: Dict[str, str] | None = None,
) -> Tuple[pd.DataFrame, List[str]]:
    """Broadcast extracted document-level header fields onto table rows when not present in columns."""
    from tonoplast.ingestion.loader import _resolve_column_mapping

    if df is None or len(df) == 0 or not header_fields:
        return df, []

    table_key = target_table.upper()
    out = df.copy()
    rename_map, _ = _resolve_column_mapping(out, table_key, explicit_mapping=explicit_mapping)
    mapped_targets = set(rename_map.values())
    warnings: List[str] = []

    promotions_by_table: Dict[str, Tuple[Tuple[str, str], ...]] = {
        "SUPPLIER_INVOICES": (
            ("invoice_number", "invoice_number"),
            ("invoice_date", "invoice_date"),
            ("po_number_ref", "po_number_ref"),
            ("asn_number", "grn_number_ref"),
            ("supplier_id", "supplier_id"),
        ),
        "ASN_LINES_RAW": (
            ("asn_number", "asn_number"),
            ("po_number_ref", "po_number_ref"),
            ("supplier_id", "supplier_id"),
            ("invoice_date", "raw_shipment_date"),
        ),
        "PURCHASE_ORDER_LINES": (
            ("po_number_ref", "po_number"),
            ("supplier_id", "supplier_id"),
            ("invoice_date", "order_date"),
        ),
    }

    for src_key, target_col in promotions_by_table.get(table_key, ()):
        if target_col in mapped_targets or target_col in out.columns:
            continue
        prov = header_fields.get(src_key)
        if prov is None or not str(prov.value).strip():
            continue
        out[target_col] = str(prov.value).strip()
        warnings.append(
            f"Document header field '{target_col}'={prov.value!r} promoted from p.{prov.page} ({prov.source_label})."
        )

    if table_key == "SUPPLIER_INVOICES" and "raw_supplier_sku" not in mapped_targets:
        # When an invoice table only has Description/Produkt/Artikelbeschreibung and no SKU column,
        # reuse description text verbatim as raw_supplier_sku rather than dropping the line.
        for cand_col in out.columns:
            norm = re.sub(r"[^a-z0-9]+", "_", str(cand_col).strip().lower()).strip("_")
            if norm in {"beschreibung", "artikelbeschreibung", "description", "product", "produkt", "item_description", "item_name"}:
                out["raw_supplier_sku"] = out[cand_col].astype(str)
                warnings.append(
                    f"No dedicated SKU column detected; mapped '{cand_col}' to 'raw_supplier_sku' for SKU audit."
                )
                break

    if table_key == "SUPPLIER_INVOICES":
        # If line total is present while unit price column is absent or blank, let loader compute
        # billed_unit_price = billed_line_amount / billed_qty cleanly (avoid missing_required failure).
        if "billed_unit_price" not in mapped_targets and "billed_unit_price" not in out.columns:
            if "billed_line_amount" in mapped_targets and "billed_qty" in mapped_targets:
                out["billed_unit_price"] = "0"
                warnings.append(
                    "Unit price column omitted in document; derived unit price from billed_line_amount / billed_qty."
                )

        # Many real-world vendor bills lack a PO number; surface '' honestly so 3-way AP flags UNMATCHED_PO.
        if "po_number_ref" not in mapped_targets and "po_number_ref" not in out.columns:
            out["po_number_ref"] = ""
            warnings.append(
                "NO_PO_REFERENCE_IN_DOCUMENT: Document had no PO reference; set 'po_number_ref' to '' for UNMATCHED_PO audit."
            )

    return out, warnings


def _read_source_bytes_and_name(
    source: str | Path | bytes | Any,
    filename: str | None,
) -> Tuple[bytes | None, str]:
    if isinstance(source, bytes):
        return source, filename or "upload.csv"
    if isinstance(source, (str, Path)):
        p = Path(source)
        return p.read_bytes(), filename or p.name
    if hasattr(source, "read"):
        if hasattr(source, "seek"):
            source.seek(0)
        data = source.read()
        if hasattr(source, "seek"):
            source.seek(0)
        raw = data if isinstance(data, bytes) else bytes(data)
        return raw, filename or "upload.csv"
    return None, filename or "upload.csv"


def _apply_header_overrides(
    header_fields: Dict[str, ExtractedFieldProvenance],
    header_overrides: Dict[str, str] | None,
) -> None:
    if not header_overrides:
        return
    for k, v in header_overrides.items():
        clean_k = str(k).strip()
        clean_v = str(v).strip() if v is not None else ""
        if not clean_k:
            continue
        if clean_v:
            header_fields[clean_k] = ExtractedFieldProvenance(
                field_name=clean_k,
                value=clean_v,
                source_label="User preview override",
                page=1,
                confidence=1.0,
                method="user_override",
                raw_snippet=clean_v,
            )
        else:
            header_fields.pop(clean_k, None)


def _check_xml_visual_discrepancy(
    xml_meta: Dict[str, Any],
    visual_cands: List[ExtractedTableCandidate],
    visual_headers: Dict[str, ExtractedFieldProvenance],
) -> List[str]:
    from tonoplast.engine.harmonizer import parse_numeric_value

    discrepancies: List[str] = []
    xml_targets = [
        float(xml_meta[k])
        for k in ("grand_total_xml", "due_payable_xml", "net_total_xml")
        if xml_meta.get(k) is not None
    ]
    vis_tot_prov = visual_headers.get("grand_total")
    if xml_targets and vis_tot_prov is not None:
        vis_grand = parse_numeric_value(vis_tot_prov.value)
        if vis_grand is not None and not any(abs(t - float(vis_grand)) <= 0.05 for t in xml_targets):
            discrepancies.append(
                f"XML_VISUAL_MISMATCH: Embedded XML GrandTotal ({xml_targets[0]:.2f}) differs from "
                f"visual PDF Grand Total ({float(vis_grand):.2f})."
            )
    xml_lines = int(xml_meta.get("line_count") or 0)
    if visual_cands and xml_lines > 0:
        vis_lines = len(visual_cands[0].dataframe)
        if vis_lines > 0 and xml_lines != vis_lines:
            discrepancies.append(
                f"XML_VISUAL_MISMATCH: Embedded XML has {xml_lines} line(s) vs {vis_lines} visual table row(s)."
            )
    return discrepancies


def extract_any_document(
    source: str | Path | bytes | Any,
    *,
    filename: str | None = None,
    sheet_name: str | int = 0,
    target_table: str | None = None,
    table_index: int | None = None,
    extraction_mode: str = "auto",
    header_overrides: Dict[str, str] | None = None,
    ocr_runner: Any = None,
) -> DocumentExtractionResult:
    """Unified any-document extractor for CSV, XLSX, text/borderless PDFs, e-invoice XML, and images.

    Preserves deterministic provenance across all extracted tables and header fields without
    fabricating missing values.
    """
    from tonoplast.ingestion.einvoice_xml import extract_einvoice_from_pdf, parse_einvoice_xml_bytes
    from tonoplast.ingestion.loader import _is_excel_filename, _load_spreadsheet_df, _raise_if_legacy_xls
    from tonoplast.ingestion.ocr_intake import (
        extract_from_image_bytes,
        extract_ocr_layout_and_headers,
        is_image_filename,
        render_pdf_pages_for_ocr,
    )
    from tonoplast.ingestion.pdf_layout import extract_pdf_layout_and_headers

    mode = (extraction_mode or "auto").strip().lower()
    if mode not in {"auto", "layout", "xml", "ocr"}:
        raise ValueError(f"Unsupported extraction_mode '{extraction_mode}'. Expected auto, layout, xml, or ocr.")

    raw_bytes, resolved_name = _read_source_bytes_and_name(source, filename)
    _raise_if_legacy_xls(resolved_name)
    lower_name = resolved_name.lower()

    # 1. Spreadsheets (CSV / XLSX / XLSM)
    if not lower_name.endswith((".pdf", ".xml")) and not is_image_filename(resolved_name):
        if _is_excel_filename(resolved_name) or True:
            df = _load_spreadsheet_df(
                raw_bytes if raw_bytes is not None else source,
                filename=resolved_name,
                sheet_name=sheet_name,
            )
            suggested, scores = classify_document_table(df)
            cand = ExtractedTableCandidate(
                table_index=0,
                pages=[1],
                score=100.0,
                columns=[str(c) for c in df.columns],
                dataframe=df,
                extraction_method="csv_xlsx",
            )
            df.attrs["intake_meta"] = {
                "extraction_method": "csv_xlsx",
                "media_kind": "spreadsheet",
                "header_fields": {},
                "warnings": [],
                "overall_confidence": 1.0,
            }
            return DocumentExtractionResult(
                filename=resolved_name,
                media_kind="spreadsheet",
                extraction_method="csv_xlsx",
                primary_df=df,
                candidate_tables=[cand],
                header_fields={},
                suggested_table=(target_table.upper() if target_table else suggested),
                table_scores=scores,
                warnings=[],
                overall_confidence=1.0,
            )

    assert raw_bytes is not None

    # 2. Standalone XML e-invoice
    if lower_name.endswith(".xml"):
        df, headers, warns, _ = parse_einvoice_xml_bytes(raw_bytes, attachment_name=resolved_name)
        _apply_header_overrides(headers, header_overrides)
        suggested, scores = classify_document_table(df, headers, "")
        cand = ExtractedTableCandidate(
            table_index=0,
            pages=[1],
            score=100.0,
            columns=[str(c) for c in df.columns],
            dataframe=df,
            extraction_method="einvoice_xml",
        )
        df.attrs["source_pages"] = [1] * len(df)
        df.attrs["intake_meta"] = {
            "extraction_method": "einvoice_xml",
            "media_kind": "xml",
            "header_fields": headers,
            "warnings": list(warns),
            "overall_confidence": 1.0,
        }
        return DocumentExtractionResult(
            filename=resolved_name,
            media_kind="xml",
            extraction_method="einvoice_xml",
            primary_df=df,
            candidate_tables=[cand],
            header_fields=headers,
            suggested_table=(target_table.upper() if target_table else suggested),
            table_scores=scores,
            warnings=warns,
            overall_confidence=1.0,
        )

    # 3. Images (WhatsApp quote photos, scanned bills)
    if is_image_filename(resolved_name):
        cands, headers, pages_txt, avg_conf, warns, backend = extract_from_image_bytes(
            raw_bytes,
            ocr_runner=ocr_runner,
        )
        _apply_header_overrides(headers, header_overrides)
        if not cands:
            raise ValueError(
                "No line-item table detected in uploaded image (try cropping closer to the line-item table or improving lighting)."
            )
        idx = 0 if table_index is None else max(0, min(int(table_index), len(cands) - 1))
        chosen = cands[idx]
        doc_text = "\n".join(txt for _, txt in pages_txt)
        suggested, scores = classify_document_table(chosen.dataframe, headers, doc_text)
        primary_df = chosen.dataframe.copy()
        primary_df.attrs["source_pages"] = list(chosen.pages)
        primary_df.attrs["intake_meta"] = {
            "extraction_method": f"ocr_image:{backend}",
            "media_kind": "image",
            "header_fields": headers,
            "warnings": list(warns),
            "overall_confidence": round(avg_conf, 3),
        }
        return DocumentExtractionResult(
            filename=resolved_name,
            media_kind="image",
            extraction_method=f"ocr_image:{backend}",
            primary_df=primary_df,
            candidate_tables=cands,
            header_fields=headers,
            suggested_table=(target_table.upper() if target_table else suggested),
            table_scores=scores,
            warnings=warns,
            overall_confidence=round(avg_conf, 3),
        )

    # 4. PDFs (ruled, borderless layout, hybrid XML, or scanned image-only PDFs)
    warnings: List[str] = []
    discrepancies: List[str] = []

    if mode == "ocr":
        rendered = render_pdf_pages_for_ocr(raw_bytes)
        cands, headers, pages_txt, avg_conf, ocr_warns, backend = extract_ocr_layout_and_headers(
            rendered,
            ocr_runner=ocr_runner,
        )
        warnings.extend(ocr_warns)
        _apply_header_overrides(headers, header_overrides)
        if not cands:
            raise ValueError("No tables found in PDF via OCR.")
        idx = 0 if table_index is None else max(0, min(int(table_index), len(cands) - 1))
        chosen = cands[idx]
        doc_text = "\n".join(txt for _, txt in pages_txt)
        suggested, scores = classify_document_table(chosen.dataframe, headers, doc_text)
        primary_df = chosen.dataframe.copy()
        primary_df.attrs["source_pages"] = list(chosen.pages)
        primary_df.attrs["intake_meta"] = {
            "extraction_method": f"ocr_pdf:{backend}",
            "media_kind": "pdf_scanned",
            "header_fields": headers,
            "warnings": list(warnings),
            "overall_confidence": round(avg_conf, 3),
        }
        return DocumentExtractionResult(
            filename=resolved_name,
            media_kind="pdf_scanned",
            extraction_method=f"ocr_pdf:{backend}",
            primary_df=primary_df,
            candidate_tables=cands,
            header_fields=headers,
            suggested_table=(target_table.upper() if target_table else suggested),
            table_scores=scores,
            warnings=warnings,
            overall_confidence=round(avg_conf, 3),
        )

    # Ensure pdfplumber extra is checked before XML/layout paths so missing tonoplast[pdf] fails consistently.
    visual_cands, visual_headers, pages_txt, is_scanned_no_text, has_images = extract_pdf_layout_and_headers(raw_bytes)
    doc_text = "\n".join(txt for _, txt in pages_txt)

    xml_res = None
    if mode in {"auto", "xml"}:
        try:
            xml_res = extract_einvoice_from_pdf(raw_bytes)
        except ValueError as exc:
            if "XXE" in str(exc) or mode == "xml":
                raise
            warnings.append(f"Embedded e-invoice XML skipped: {exc}")

    if mode == "xml":
        if xml_res is None:
            raise ValueError("No embedded ZUGFeRD/Factur-X/UBL XML payload found in PDF.")
        fname, xdf, xhdrs, xwarns, _ = xml_res
        _apply_header_overrides(xhdrs, header_overrides)
        warnings.extend(xwarns)
        cand = ExtractedTableCandidate(
            table_index=0,
            pages=[1],
            score=100.0,
            columns=[str(c) for c in xdf.columns],
            dataframe=xdf,
            extraction_method=f"einvoice_xml:{fname}",
        )
        suggested, scores = classify_document_table(xdf, xhdrs, doc_text)
        xdf.attrs["source_pages"] = [1] * len(xdf)
        xdf.attrs["intake_meta"] = {
            "extraction_method": f"einvoice_xml:{fname}",
            "media_kind": "pdf_hybrid_xml",
            "header_fields": xhdrs,
            "warnings": list(warnings),
            "overall_confidence": 1.0,
        }
        return DocumentExtractionResult(
            filename=resolved_name,
            media_kind="pdf_hybrid_xml",
            extraction_method=f"einvoice_xml:{fname}",
            primary_df=xdf,
            candidate_tables=[cand],
            header_fields=xhdrs,
            suggested_table=(target_table.upper() if target_table else suggested),
            table_scores=scores,
            warnings=warnings,
            overall_confidence=1.0,
        )

    # Scanned/image-only PDF automatic OCR fallback in 'auto' mode
    if mode == "auto" and is_scanned_no_text and has_images and xml_res is None:
        rendered = render_pdf_pages_for_ocr(raw_bytes)
        cands, ocr_hdrs, ocr_pages_txt, avg_conf, ocr_warns, backend = extract_ocr_layout_and_headers(
            rendered,
            ocr_runner=ocr_runner,
        )
        warnings.extend(ocr_warns)
        _apply_header_overrides(ocr_hdrs, header_overrides)
        if not cands:
            raise ValueError("No tables found in PDF (scanned PDF OCR found no structured line-item table).")
        idx = 0 if table_index is None else max(0, min(int(table_index), len(cands) - 1))
        chosen = cands[idx]
        ocr_text = "\n".join(txt for _, txt in ocr_pages_txt)
        suggested, scores = classify_document_table(chosen.dataframe, ocr_hdrs, ocr_text)
        primary_df = chosen.dataframe.copy()
        primary_df.attrs["source_pages"] = list(chosen.pages)
        primary_df.attrs["intake_meta"] = {
            "extraction_method": f"ocr_pdf:{backend}",
            "media_kind": "pdf_scanned",
            "header_fields": ocr_hdrs,
            "warnings": list(warnings),
            "overall_confidence": round(avg_conf, 3),
        }
        return DocumentExtractionResult(
            filename=resolved_name,
            media_kind="pdf_scanned",
            extraction_method=f"ocr_pdf:{backend}",
            primary_df=primary_df,
            candidate_tables=cands,
            header_fields=ocr_hdrs,
            suggested_table=(target_table.upper() if target_table else suggested),
            table_scores=scores,
            warnings=warnings,
            overall_confidence=round(avg_conf, 3),
        )

    # Hybrid auto mode: XML + visual layout cross-verification
    all_cands: List[ExtractedTableCandidate] = []
    merged_headers: Dict[str, ExtractedFieldProvenance] = dict(visual_headers)
    overall_conf = 0.95
    media_kind = "pdf_text"

    if mode == "auto" and xml_res is not None:
        fname, xdf, xhdrs, xwarns, xmeta = xml_res
        discrepancies = _check_xml_visual_discrepancy(xmeta, visual_cands, visual_headers)
        warnings.extend(xwarns)
        warnings.extend(discrepancies)
        media_kind = "pdf_hybrid_xml"
        for k, v in xhdrs.items():
            merged_headers[k] = v
        xml_cand = ExtractedTableCandidate(
            table_index=0,
            pages=[1],
            score=120.0,
            columns=[str(c) for c in xdf.columns],
            dataframe=xdf,
            extraction_method=f"einvoice_xml:{fname}",
            header_confidence=1.0,
        )
        all_cands = [xml_cand] + visual_cands
        for i, c in enumerate(all_cands):
            c.table_index = i
        overall_conf = 1.0
    else:
        all_cands = visual_cands

    if not all_cands:
        if is_scanned_no_text:
            raise ValueError("No tables found in PDF (scanned/image-only PDFs need OCR first).")
        raise ValueError("No tables found in PDF (scanned/image-only PDFs need OCR first).")

    _apply_header_overrides(merged_headers, header_overrides)
    idx = 0 if table_index is None else max(0, min(int(table_index), len(all_cands) - 1))
    chosen = all_cands[idx]
    suggested, scores = classify_document_table(chosen.dataframe, merged_headers, doc_text)
    primary_df = chosen.dataframe.copy()
    primary_df.attrs["source_pages"] = list(chosen.pages)
    primary_df.attrs["intake_meta"] = {
        "extraction_method": chosen.extraction_method,
        "media_kind": media_kind,
        "header_fields": merged_headers,
        "warnings": list(warnings),
        "overall_confidence": overall_conf,
        "xml_visual_discrepancies": discrepancies,
    }
    return DocumentExtractionResult(
        filename=resolved_name,
        media_kind=media_kind,
        extraction_method=chosen.extraction_method,
        primary_df=primary_df,
        candidate_tables=all_cands,
        header_fields=merged_headers,
        suggested_table=(target_table.upper() if target_table else suggested),
        table_scores=scores,
        warnings=warnings,
        overall_confidence=overall_conf,
        xml_visual_discrepancies=discrepancies,
    )
