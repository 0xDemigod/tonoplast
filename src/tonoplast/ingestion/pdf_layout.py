"""Layout-aware table extraction from ruled and borderless PDFs or OCR word boxes.

Combines deterministic pdfplumber ruled-grid extraction with X/Y coordinate-clustered
borderless table reconstruction, multi-line row/header merging, compound Qty+UOM
splitting, and document-header key-value promotion. Zero LLM arithmetic.
"""

from __future__ import annotations

from io import BytesIO
import os
from pathlib import Path
import re
import statistics
from typing import Any, BinaryIO, Dict, List, Optional, Sequence, Tuple

import pandas as pd

from tonoplast.engine.harmonizer import parse_numeric_value
from tonoplast.ingestion.doc_intake import (
    ExtractedFieldProvenance,
    ExtractedTableCandidate,
    LayoutWord,
    extract_header_metadata,
    extract_price_basis_divisor,
    split_qty_and_uom,
)

_DEFAULT_MAX_PDF_PAGES = 50

# Semantic role mapping used both for header-band detection and table candidate scoring.
_ROLE_LEXICON: Dict[str, Tuple[str, ...]] = {
    "pos": ("pos", "pos_nr", "nr", "sl", "sr", "sl_no", "sr_no", "item_no", "line_no", "position"),
    "sku": (
        "sku",
        "art",
        "art_nr",
        "art_nr_lief",
        "art_nr_kunde",
        "artikel",
        "artikelnummer",
        "unsere_art_nr",
        "material",
        "material_beschreibung",
        "part_no",
        "part_number",
        "part_num",
        "item_code",
        "produkt",
        "product",
        "gtin",
        "hsn",
        "hsn_sac",
        "merchant_sku",
        "msku",
        "seller_sku",
        "variant_sku",
        "supplier_sku",
        "vendor_sku",
    ),
    "desc": (
        "beschreibung",
        "artikelbeschreibung",
        "bezeichnung",
        "description",
        "designation",
        "item_name",
        "particulars",
        "leistungsbeschreibung",
        "warenbezeichnung",
        "goods",
        "material_desc",
    ),
    "qty": (
        "menge",
        "qty",
        "quantity",
        "quantite",
        "anzahl",
        "ordered_qty",
        "shipped_qty",
        "billed_qty",
        "invoiced_qty",
        "open_quantity",
        "quantity_ordered",
        "product_qty",
    ),
    "uom": (
        "einheit",
        "meng_einheit",
        "me",
        "uom",
        "unit",
        "units",
        "vke",
        "vke_geb",
        "pack_unit",
        "order_unit",
        "unit_of_measure",
    ),
    "price": (
        "preis",
        "nettopreis",
        "einzelpreis",
        "einzel",
        "preis_einheit",
        "unit_price",
        "price",
        "rate",
        "prix",
        "prix_unitaire",
        "pu_ht",
        "basispreis",
        "quoted_rate",
        "unit_rate",
    ),
    "amount": (
        "betrag",
        "netto",
        "nettobetrag",
        "nettowert",
        "entgelt",
        "positionsbetrag",
        "gesamtpreis",
        "gesamtbetrag",
        "gesamt",
        "summe",
        "total",
        "line_amount",
        "montant",
        "prix_ht",
        "taxable_value",
        "value",
    ),
    "tax": ("ust", "mwst", "steuersatz", "steuer", "vat", "tax", "gst", "igst", "cgst", "sgst", "rem", "rabatt"),
}

_TOKEN_TO_ROLE: Dict[str, str] = {}
for _role, _tokens in _ROLE_LEXICON.items():
    for _tok in _tokens:
        _TOKEN_TO_ROLE[_tok] = _role

_NOISE_TABLE_TOKENS = frozenset(
    {
        "ust_satz",
        "steueraufschlusselung",
        "steuerbetrag",
        "basisbetrag",
        "taxe",
        "tva_collectee",
        "falligkeit",
        "teilzahlung",
        "liefer_und_leistungsdatum",
        "date_de_facture",
        "conditions_de_paiement",
        "votre_reference",
    }
)

_FOOTER_STOP_RE = re.compile(
    r"^\s*(?:"
    r"zwischensumme|summe\s+netto|nettobetrag|gesamtbetrag|gesamtsumme|"
    r"rechnungsbetrag|rechnungssumme|belegsummen|zahlbetrag|"
    r"steueraufschl[üu]sselung|ust\.\s*satz|ust\.\s*gesamt|zuz[üu]glich\s+umsatzsteuer|"
    r"total\s+before\s+tax|total\s+tax|total\s+amount|total\s+ht|total\s+ttc|total\s+taxes|"
    r"net\s+total|vat\s+total|due\s+payable|grand\s+total|sub\s*-?\s*total|"
    r"taxable\s+amount|invoice\s+total|"
    r"zahlungsbedingungen|zahlungsinformationen|zahlungsart|zahlungstyp|"
    r"bankverbindung|bankverbindungen|iban\b|lieferbedingung|warnung\s+vor\s+betrug|"
    r"powered\s+by\s+|notes\s*:"
    r")",
    re.IGNORECASE,
)

_PAGE_FOOTER_RE = re.compile(
    r"^\s*(?:seite|page)\s+\d+(?:\s*(?:von|of|/)\s*\d+)?\s*$",
    re.IGNORECASE,
)

_KNOWN_MULTIWORD_HEADERS = frozenset(
    {
        "prix unitaire",
        "prix ht",
        "unit price",
        "line amount",
        "net amount",
        "total amount",
        "taxable value",
        "item code",
        "item name",
        "part number",
        "part no",
        "order unit",
        "open quantity",
        "product qty",
        "ust %",
        "mwst %",
        "einzel / eur",
        "gesamt / eur",
    }
)


def _norm_tok(text: str) -> str:
    cleaned = (
        text.replace("ä", "a")
        .replace("ö", "o")
        .replace("ü", "u")
        .replace("ß", "ss")
        .replace("é", "e")
        .replace("è", "e")
        .replace("ê", "e")
        .replace("Ä", "a")
        .replace("Ö", "o")
        .replace("Ü", "u")
    )
    return re.sub(r"[^a-z0-9]+", "_", cleaned.strip().lower()).strip("_")


def _classify_header_token(text: str) -> Optional[str]:
    norm = _norm_tok(text)
    if not norm:
        return None
    if norm in _TOKEN_TO_ROLE:
        return _TOKEN_TO_ROLE[norm]
    # Handle joined slash headers like Material/Beschreibung, Einzel/€, Gesamt/€
    parts = [p for p in re.split(r"[/|]+", text) if p.strip()]
    for part in parts:
        p_norm = _norm_tok(part)
        if p_norm in _TOKEN_TO_ROLE:
            return _TOKEN_TO_ROLE[p_norm]
    # Prefix checks for abbreviations like "Meng.-" or "Nettopreis:"
    for prefix, role in (
        ("einzel", "price"),
        ("nettopreis", "price"),
        ("positionsbetrag", "amount"),
        ("gesamtpreis", "amount"),
        ("nettobetrag", "amount"),
        ("beschreibung", "desc"),
        ("artikelbeschr", "desc"),
        ("bezeichnung", "desc"),
        ("art_nr", "sku"),
        ("artikel", "sku"),
        ("quantit", "qty"),
        ("meng", "qty"),
    ):
        if norm.startswith(prefix):
            return role
    return None


def _resolve_max_pdf_pages() -> int:
    raw = os.getenv("TONOPLAST_MAX_PDF_PAGES", str(_DEFAULT_MAX_PDF_PAGES)).strip()
    try:
        return max(1, min(500, int(raw)))
    except ValueError:
        return _DEFAULT_MAX_PDF_PAGES


def dedupe_table_headers(raw_header: List[str]) -> List[str]:
    """Ensure unique, non-empty table column names so DataFrame/pd.concat cannot fail."""
    used: set[str] = set()
    deduped: List[str] = []
    for idx, col in enumerate(raw_header):
        cleaned = re.sub(r"\s+", " ", str(col or "")).strip()
        base = cleaned or f"column_{idx + 1}"
        candidate = base
        suffix = 2
        while candidate in used:
            candidate = f"{base}_{suffix}"
            suffix += 1
        used.add(candidate)
        deduped.append(candidate)
    return deduped


def _score_table_candidate(columns: List[str], rows: List[List[str]]) -> float:
    """Rank candidate tables so line-item tables beat metadata boxes and VAT mini-tables."""
    if not columns or not rows:
        return -100.0
    roles: set[str] = set()
    noise_hits = 0
    for col in columns:
        norm = _norm_tok(col)
        if norm in _NOISE_TABLE_TOKENS:
            noise_hits += 1
        role = _classify_header_token(col)
        if role:
            roles.add(role)
        else:
            for w in col.split():
                r2 = _classify_header_token(w)
                if r2:
                    roles.add(r2)

    score = len(roles) * 18.0
    if "qty" in roles and ("price" in roles or "amount" in roles):
        score += 30.0
    if "sku" in roles or "desc" in roles:
        score += 15.0
    if len(columns) >= 4:
        score += 12.0
    elif len(columns) <= 2:
        score -= 35.0

    # Penalize pure VAT summary or payment tables unless nothing else exists.
    if roles and roles.issubset({"tax", "price", "amount"}) and "qty" not in roles and "desc" not in roles and "sku" not in roles:
        score -= 45.0
    score -= noise_hits * 25.0

    # Reward tables whose body rows actually hold numeric qty/amounts.
    numeric_rows = 0
    for row in rows[:20]:
        if any(parse_numeric_value(c) is not None or split_qty_and_uom(c)[1] is not None for c in row):
            numeric_rows += 1
    score += min(15.0, numeric_rows * 2.5)
    score += min(8.0, len(rows) * 0.5)
    return score


def _group_words_into_lines(words: Sequence[LayoutWord]) -> List[List[LayoutWord]]:
    if not words:
        return []
    heights = [max(4.0, w.bottom - w.top) for w in words]
    h_med = statistics.median(heights) if heights else 10.0
    y_tol = max(3.5, 0.45 * h_med)

    sorted_words = sorted(words, key=lambda w: ((w.top + w.bottom) / 2.0, w.x0))
    lines: List[List[LayoutWord]] = []
    line_centers: List[float] = []

    for w in sorted_words:
        cy = (w.top + w.bottom) / 2.0
        if lines and abs(cy - line_centers[-1]) <= y_tol:
            lines[-1].append(w)
            # Smooth running center slightly for mildly tilted scan lines
            line_centers[-1] = sum((x.top + x.bottom) / 2.0 for x in lines[-1]) / len(lines[-1])
        else:
            lines.append([w])
            line_centers.append(cy)

    for ln in lines:
        ln.sort(key=lambda w: w.x0)
    return lines


def _extract_header_tokens_from_line(line: Sequence[LayoutWord], h_med: float) -> List[Tuple[float, float, str, Optional[str]]]:
    """Split a header Y-line into candidate column tokens without gluing distinct column roles."""
    tokens: List[Tuple[float, float, str, Optional[str]]] = []
    for w in line:
        txt = w.text.strip()
        if not txt:
            continue
        role = _classify_header_token(txt)
        if not tokens:
            tokens.append((w.x0, w.x1, txt, role))
            continue

        prev_x0, prev_x1, prev_txt, prev_role = tokens[-1]
        gap = w.x0 - prev_x1
        combined = f"{prev_txt} {txt}"
        comb_norm = _norm_tok(combined).replace("_", " ")

        should_merge = False
        if comb_norm in _KNOWN_MULTIWORD_HEADERS:
            should_merge = True
        elif gap <= max(3.5, 0.42 * h_med):
            # Never merge two words that individually denote different column roles
            # (e.g. "Beschreibung" [desc] + "Nettopreis" [price] with narrow gap).
            if prev_role and role and prev_role != role:
                should_merge = False
            elif role in {"qty", "price", "amount", "uom", "tax"} and prev_role in {"sku", "desc", "pos", "qty", "price", "amount"}:
                should_merge = False
            else:
                should_merge = True

        if should_merge:
            comb_role = _classify_header_token(combined) or prev_role or role
            tokens[-1] = (prev_x0, max(prev_x1, w.x1), combined, comb_role)
        else:
            tokens.append((w.x0, w.x1, txt, role))
    return tokens


def _find_best_header_line_idx(lines: List[List[LayoutWord]], h_med: float) -> Optional[int]:
    best_idx: Optional[int] = None
    best_score = -1.0

    for idx, line in enumerate(lines):
        tokens = _extract_header_tokens_from_line(line, h_med)
        if len(tokens) < 3:
            continue
        roles = {r for _, _, _, r in tokens if r is not None}
        # Special case: Mustang English uses "Amount" (=qty) + "Product" + "VAT" + "Price" + "Total"
        raw_texts = [_norm_tok(t[2]) for t in tokens]
        if "amount" in raw_texts and "total" in raw_texts:
            roles.add("qty")
        if len(roles) < 2:
            continue

        noise_hits = sum(1 for t in raw_texts if t in _NOISE_TABLE_TOKENS)
        if noise_hits > 0:
            continue
        if roles.issubset({"tax", "price", "amount"}) and "qty" not in roles and "desc" not in roles and "sku" not in roles:
            continue

        # Must have at least qty or price/amount alongside sku/desc to look like a real item table
        if not (("qty" in roles or "price" in roles or "amount" in roles) and ("sku" in roles or "desc" in roles or "qty" in roles)):
            continue

        score = len(roles) * 10.0 + len(tokens) * 1.5
        if "qty" in roles:
            score += 8.0
        if "price" in roles or "amount" in roles:
            score += 8.0
        if "sku" in roles or "desc" in roles:
            score += 6.0

        # Ensure there is at least one non-header data line below it
        if idx + 1 >= len(lines):
            continue
        if score > best_score:
            best_score = score
            best_idx = idx

    return best_idx


def _line_is_data_like(line: Sequence[LayoutWord]) -> bool:
    texts = [w.text.strip() for w in line if w.text.strip()]
    if not texts:
        return False
    num_hits = sum(
        1 for t in texts if parse_numeric_value(t) is not None or split_qty_and_uom(t)[1] is not None
    )
    return num_hits >= 2 or (len(texts) >= 3 and re.fullmatch(r"\d{1,4}", texts[0]) is not None and num_hits >= 1)


def _merge_header_band_columns(
    lines: List[List[LayoutWord]],
    anchor_idx: int,
    h_med: float,
) -> Tuple[List[Dict[str, Any]], int]:
    """Expand anchor header row to include wrapped multi-line header labels above/below."""
    anchor_tokens = _extract_header_tokens_from_line(lines[anchor_idx], h_med)
    cols: List[Dict[str, Any]] = [
        {"x0": x0, "x1": x1, "parts": [txt], "role": role}
        for x0, x1, txt, role in anchor_tokens
    ]

    anchor_y = statistics.median((w.top + w.bottom) / 2.0 for w in lines[anchor_idx])
    header_end_idx = anchor_idx

    # Check up to 2 lines above and 2 lines below for stacked multi-line headers
    candidate_indices = [i for i in range(max(0, anchor_idx - 2), min(len(lines), anchor_idx + 3)) if i != anchor_idx]
    for i in candidate_indices:
        ln = lines[i]
        ly = statistics.median((w.top + w.bottom) / 2.0 for w in ln)
        if abs(ly - anchor_y) > 3.2 * h_med:
            continue
        if _line_is_data_like(ln):
            if i > anchor_idx:
                break
            continue
        joined = " ".join(w.text for w in ln)
        if _FOOTER_STOP_RE.match(joined):
            continue
        # Only pull non-sentence lines (skip metadata with ':'/'@' or long remarks above header)
        if i < anchor_idx and (":" in joined or "@" in joined):
            continue
        if len(joined) > 65 and len(ln) > 7 and _classify_header_token(ln[0].text) is None:
            continue

        ln_tokens = _extract_header_tokens_from_line(ln, h_med)
        used_any = False
        for x0, x1, txt, role in ln_tokens:
            # Find overlapping column; never merge a distinct column role across negative gap
            best_c = None
            best_overlap = -1e9
            for c_idx, c in enumerate(cols):
                ov = min(c["x1"], x1) - max(c["x0"], x0)
                if ov > best_overlap:
                    best_overlap = ov
                    best_c = c_idx
            target_role = cols[best_c]["role"] if best_c is not None else None
            role_conflict = bool(role and target_role and role != target_role)
            min_ov_needed = 2.0 if role_conflict else -4.0
            if best_c is not None and best_overlap > min_ov_needed:
                cols[best_c]["x0"] = min(cols[best_c]["x0"], x0)
                cols[best_c]["x1"] = max(cols[best_c]["x1"], x1)
                cols[best_c]["parts"].append((ly, txt))
                if not cols[best_c]["role"] and role:
                    cols[best_c]["role"] = role
                used_any = True
            elif role is not None or txt.endswith("-") or txt.startswith("("):
                # New column sitting in a gap (e.g. "Art-Nr-Kunde", "Menge", or "Positions- betrag")
                cols.append({"x0": x0, "x1": x1, "parts": [(ly, txt)], "role": role})
                cols.sort(key=lambda c: c["x0"])
                used_any = True
        if used_any and i > header_end_idx:
            header_end_idx = i

    # Normalize parts ordering vertically
    for c in cols:
        ordered_parts: List[str] = []
        for item in c["parts"]:
            if isinstance(item, tuple):
                ordered_parts.append(item[1])
            else:
                ordered_parts.append(str(item))
        # Deduplicate stacked column headers cleanly while keeping order
        c["name"] = " ".join(p.rstrip("-") if p.endswith("-") else p for p in ordered_parts).strip()
        if c["role"] is None:
            c["role"] = _classify_header_token(c["name"])
    cols.sort(key=lambda c: c["x0"])

    # Normalize "Amount" (=Qty) vs "Total" (=Amount) disambiguation
    raw_norms = [_norm_tok(c["name"]) for c in cols]
    if "amount" in raw_norms and "total" in raw_norms:
        for c in cols:
            if _norm_tok(c["name"]) == "amount":
                c["role"] = "qty"
    return cols, header_end_idx


def _refine_column_boundaries(
    cols: List[Dict[str, Any]],
    body_lines: Sequence[Sequence[LayoutWord]],
) -> List[Tuple[float, float]]:
    """Compute column X-intervals [left, right] combining header positions and body gutters."""
    k = len(cols)
    if k == 0:
        return []
    if k == 1:
        return [(0.0, 1e6)]

    # Start with midpoints between adjacent header columns
    bounds: List[float] = []
    for j in range(k - 1):
        c_left = cols[j]
        c_right = cols[j + 1]
        default_split = (c_left["x1"] + c_right["x0"]) / 2.0
        # If left column is numeric/right-aligned or right column is right-aligned,
        # inspect body word intervals near [c_left["x0"], c_right["x1"]] for empty gutter valleys.
        window_lo = c_left["x0"] + 2.0
        window_hi = c_right["x1"] - 2.0
        if window_hi > window_lo + 4.0 and body_lines:
            # Sample x positions along [window_lo, window_hi]
            occ_left_max: List[float] = []
            occ_right_min: List[float] = []
            for ln in body_lines[:12]:
                ln_txt = " ".join(w.text for w in ln)
                if _FOOTER_STOP_RE.match(ln_txt):
                    break
                for w in ln:
                    wc = (w.x0 + w.x1) / 2.0
                    if c_left["x0"] - 8.0 <= wc <= default_split + 8.0 and w.x1 <= c_right["x1"]:
                        if abs(w.x0 - c_left["x0"]) < abs(w.x1 - c_right["x1"]):
                            occ_left_max.append(w.x1)
                    if default_split - 8.0 <= wc <= c_right["x1"] + 8.0 and w.x0 >= c_left["x0"]:
                        if abs(w.x1 - c_right["x1"]) <= abs(w.x0 - c_left["x0"]):
                            occ_right_min.append(w.x0)
            if occ_left_max and occ_right_min:
                cand_lo = max(occ_left_max)
                cand_hi = min(occ_right_min)
                if cand_lo < cand_hi and window_lo <= (cand_lo + cand_hi) / 2.0 <= window_hi:
                    default_split = (cand_lo + cand_hi) / 2.0
        bounds.append(default_split)

    intervals: List[Tuple[float, float]] = []
    for j in range(k):
        lo = -1e6 if j == 0 else bounds[j - 1]
        hi = 1e6 if j == k - 1 else bounds[j]
        intervals.append((lo, hi))
    return intervals


def _assign_line_to_columns(
    line: Sequence[LayoutWord],
    cols: List[Dict[str, Any]],
    intervals: List[Tuple[float, float]],
) -> List[str]:
    cells = [""] * len(cols)
    for w in line:
        xc = (w.x0 + w.x1) / 2.0
        best_j = 0
        best_ov = -1e9
        for j, (lo, hi) in enumerate(intervals):
            ov = min(hi, w.x1) - max(lo, w.x0)
            if lo <= xc < hi:
                best_j = j
                break
            if ov > best_ov:
                best_ov = ov
                best_j = j
        cells[best_j] = (cells[best_j] + " " + w.text).strip() if cells[best_j] else w.text.strip()
    return cells


def _extract_secondary_sku_from_continuation(text: str) -> Optional[str]:
    m_mat = re.search(
        r"(?:Ihre\s+Mat\.?-Nr\.?|Mat\.?-Nr\.?|GTIN|EAN|Art\.?-Nr\.?|Part\s*No\.?|SKU)\s*[:#]?\s*([A-Z0-9][A-Z0-9\-/_.]{2,30})",
        text,
        re.IGNORECASE,
    )
    if m_mat:
        return m_mat.group(1).strip()
    return None


def _postprocess_extracted_table(
    columns: List[str],
    rows: List[List[str]],
    pages: List[int],
    row_confs: List[float],
) -> Tuple[List[str], List[List[str]], List[int], List[float]]:
    """Disambiguate '#'/Amount headers, split Qty+UOM cells, and apply price-basis scaling."""
    if not columns or not rows:
        return columns, rows, pages, row_confs

    out_cols = list(columns)
    out_rows = [list(r) for r in rows]

    norm_cols = [_norm_tok(c) for c in out_cols]
    # Disambiguate invoices using "Amount" for Qty + "Total" for line amount, or "#" for Qty
    if "amount" in norm_cols and "total" in norm_cols:
        out_cols[norm_cols.index("amount")] = "Quantity"
        norm_cols = [_norm_tok(c) for c in out_cols]
    elif "#" in out_cols and any(t in norm_cols for t in ("summe", "total", "betrag")) and any(
        t in norm_cols for t in ("einzelpreis", "price", "preis", "unit_price")
    ):
        q_i = out_cols.index("#")
        if any(parse_numeric_value(r[q_i]) is not None for r in out_rows):
            out_cols[q_i] = "Quantity"

    roles = [_classify_header_token(c) for c in out_cols]
    qty_idx = roles.index("qty") if "qty" in roles else None
    uom_idx = roles.index("uom") if "uom" in roles else None
    price_idx = roles.index("price") if "price" in roles else None

    # Split compound Qty+UOM cells (e.g. "20 Stk", "5Unit(s)", "24.150 kg") when no UOM column exists
    if qty_idx is not None and uom_idx is None:
        split_hits = 0
        parsed_pairs: List[Tuple[str, Optional[str]]] = []
        for r in out_rows:
            q_part, u_part = split_qty_and_uom(r[qty_idx])
            if u_part:
                split_hits += 1
            parsed_pairs.append((q_part, u_part))
        if split_hits > 0:
            out_cols.insert(qty_idx + 1, "UOM")
            for idx, r in enumerate(out_rows):
                q_part, u_part = parsed_pairs[idx]
                r[qty_idx] = q_part
                r.insert(qty_idx + 1, u_part or "EA")
            if price_idx is not None and price_idx > qty_idx:
                price_idx += 1

    # Handle price-basis denominators (e.g. "123,45 EUR per 1000 kg" -> 0.12345)
    if price_idx is not None:
        for r in out_rows:
            cell = r[price_idx]
            divisor = extract_price_basis_divisor(cell)
            if divisor > 1.0:
                first_line = re.sub(r"\b(?:per|pro|je|/)\s*\d[\d.,']*\s*[A-Za-z]*", "", cell, flags=re.IGNORECASE).strip()
                base_num = parse_numeric_value(first_line)
                if base_num is not None:
                    r[price_idx] = f"{round(base_num / divisor, 6):g}"

    return dedupe_table_headers(out_cols), out_rows, pages, row_confs


def extract_layout_table_candidates(
    words_by_page: Dict[int, List[LayoutWord]],
) -> List[ExtractedTableCandidate]:
    """Reconstruct borderless and semi-structured multi-page tables from page words."""
    if not words_by_page:
        return []

    candidates: List[ExtractedTableCandidate] = []
    active_schema: Optional[Tuple[List[Dict[str, Any]], List[Tuple[float, float]], List[str]]] = None
    active_rows: List[List[str]] = []
    active_pages: List[int] = []
    active_confs: List[float] = []

    def _flush_active() -> None:
        nonlocal active_schema, active_rows, active_pages, active_confs
        if active_schema is None or not active_rows:
            active_schema = None
            active_rows = []
            active_pages = []
            active_confs = []
            return
        cols_meta, _, col_names = active_schema
        p_cols, p_rows, p_pages, p_confs = _postprocess_extracted_table(col_names, active_rows, active_pages, active_confs)
        score = _score_table_candidate(p_cols, p_rows)
        df = pd.DataFrame(p_rows, columns=p_cols, dtype=str).replace("", pd.NA)
        df.attrs["source_pages"] = p_pages
        candidates.append(
            ExtractedTableCandidate(
                table_index=len(candidates),
                pages=p_pages,
                score=score,
                columns=p_cols,
                dataframe=df,
                extraction_method="layout_words",
                header_confidence=1.0,
                cell_confidences=p_confs,
            )
        )
        active_schema = None
        active_rows = []
        active_pages = []
        active_confs = []

    for page_num in sorted(words_by_page.keys()):
        page_words = words_by_page[page_num]
        if not page_words:
            continue
        heights = [max(4.0, w.bottom - w.top) for w in page_words]
        h_med = statistics.median(heights) if heights else 10.0
        lines = _group_words_into_lines(page_words)
        if not lines:
            continue

        anchor_idx = _find_best_header_line_idx(lines, h_med)
        if anchor_idx is None:
            # No new header on this page: if an active table is still open, check if body continues
            if active_schema is None:
                continue
            cols_meta, intervals, _ = active_schema
            start_idx = 0
        else:
            cols_meta, header_end_idx = _merge_header_band_columns(lines, anchor_idx, h_med)
            col_names = [c["name"] for c in cols_meta]
            body_preview = lines[header_end_idx + 1 :]
            intervals = _refine_column_boundaries(cols_meta, body_preview)

            if active_schema is not None and len(active_schema[2]) == len(col_names) and [
                _norm_tok(x) for x in active_schema[2]
            ] == [_norm_tok(x) for x in col_names]:
                # Same header repeated on continuation page
                cols_meta, intervals, _ = active_schema
                start_idx = header_end_idx + 1
            else:
                _flush_active()
                active_schema = (cols_meta, intervals, col_names)
                start_idx = header_end_idx + 1

        roles = [c["role"] for c in cols_meta]
        pos_idx = roles.index("pos") if "pos" in roles else None
        sku_idx = roles.index("sku") if "sku" in roles else None
        desc_idx = roles.index("desc") if "desc" in roles else None
        qty_idx = roles.index("qty") if "qty" in roles else None
        price_idx = roles.index("price") if "price" in roles else None
        amt_idx = roles.index("amount") if "amount" in roles else None

        prev_row_y: Optional[float] = None
        for ln_idx in range(start_idx, len(lines)):
            ln = lines[ln_idx]
            ln_y = statistics.median((w.top + w.bottom) / 2.0 for w in ln)
            joined_line = " ".join(w.text for w in ln).strip()
            if not joined_line:
                continue
            if _PAGE_FOOTER_RE.match(joined_line):
                continue
            if re.fullmatch(r"[-_=.\s]{5,}", joined_line):
                continue
            if _FOOTER_STOP_RE.match(joined_line):
                _flush_active()
                break
            # Detect right-aligned summary labels ("Total HT -218,48 €" or "Zwischensumme 2.981,32 EUR")
            if re.search(
                r"\b(?:Zwischensumme|Total\s+HT|Total\s+TTC|Total\s+taxes|TotalBeforeTax|TotalAmount|"
                r"Rechnungssumme|Summe\s+netto|Nettobetrag|Gesamtbetrag|Gesamtsumme)\b",
                joined_line,
                re.IGNORECASE,
            ):
                _flush_active()
                break

            cells = _assign_line_to_columns(ln, cols_meta, intervals)
            has_qty_val = qty_idx is not None and (
                parse_numeric_value(cells[qty_idx]) is not None or split_qty_and_uom(cells[qty_idx])[1] is not None
            )
            has_price_val = price_idx is not None and parse_numeric_value(cells[price_idx]) is not None
            has_amt_val = amt_idx is not None and parse_numeric_value(cells[amt_idx]) is not None
            has_pos_val = pos_idx is not None and bool(re.fullmatch(r"\d{1,4}", cells[pos_idx].strip()))

            # Detect lone right-side Line Amount appearing on the sub-line slightly below item line
            only_amt_on_subline = (
                amt_idx is not None
                and has_amt_val
                and not has_qty_val
                and not has_price_val
                and not has_pos_val
                and all(not cells[j].strip() for j in range(len(cells)) if j != amt_idx)
            )
            if only_amt_on_subline and active_rows and not active_rows[-1][amt_idx].strip():
                active_rows[-1][amt_idx] = cells[amt_idx].strip()
                prev_row_y = ln_y
                continue

            # A Pos-only line with empty Qty/Price/Amount is typically a vertically offset Pos tag
            # belonging to the active item row (e.g., FeRD 2.2 stylesheets), not a separate item.
            has_numeric_body = (
                (has_qty_val and (has_price_val or has_amt_val))
                or (has_price_val and has_amt_val)
                or (has_pos_val and (has_qty_val or has_price_val or has_amt_val))
            )
            has_any_numeric_table = (qty_idx is not None) or (price_idx is not None) or (amt_idx is not None)
            is_new_row = has_numeric_body or (has_pos_val and not has_any_numeric_table)
            if is_new_row:
                active_rows.append(cells)
                active_pages.append(page_num)
                row_conf = min((w.confidence for w in ln), default=1.0)
                active_confs.append(row_conf)
                prev_row_y = ln_y
                continue

            # Continuation line below an active item row (wrapped Pos, SKU, description, or price basis)
            if active_rows and prev_row_y is not None and (ln_y - prev_row_y) <= 3.0 * h_med:
                prev = active_rows[-1]
                if has_pos_val and pos_idx is not None and not prev[pos_idx].strip():
                    prev[pos_idx] = cells[pos_idx].strip()
                # Price basis continuation ("per 1000 kg")
                if price_idx is not None and cells[price_idx].strip() and extract_price_basis_divisor(cells[price_idx]) > 1.0:
                    prev[price_idx] = f"{prev[price_idx]} {cells[price_idx]}".strip()
                # Wrapped SKU under SKU column
                if sku_idx is not None and cells[sku_idx].strip():
                    sku_cand = cells[sku_idx].strip()
                    if not prev[sku_idx].strip():
                        prev[sku_idx] = sku_cand
                    elif prev[sku_idx].strip().upper() in {"GTIN:", "ART-NR:", "SKU:"}:
                        prev[sku_idx] = sku_cand
                # Continuation description / secondary buyer SKU
                text_idx = desc_idx if desc_idx is not None else sku_idx
                cont_parts = [
                    cells[j].strip()
                    for j in range(len(cells))
                    if j not in {price_idx, pos_idx} and cells[j].strip()
                ]
                cont_text = " ".join(cont_parts).strip()
                if cont_text and text_idx is not None:
                    prev[text_idx] = (prev[text_idx] + " " + cont_text).strip() if prev[text_idx] else cont_text
                if sku_idx is not None and not prev[sku_idx].strip():
                    sec_sku = _extract_secondary_sku_from_continuation(cont_text)
                    if sec_sku:
                        prev[sku_idx] = sec_sku
                prev_row_y = ln_y
            elif active_rows and prev_row_y is not None and (ln_y - prev_row_y) > 4.5 * h_med:
                # Significant whitespace gap into non-table prose
                _flush_active()
                break

    _flush_active()
    return candidates


def _extract_ruled_candidates_from_pdf(pdf: Any) -> List[ExtractedTableCandidate]:
    """Extract ruled-grid tables from pdfplumber while scoring and skipping 1-2 col decoys."""
    grouped: Dict[Tuple[str, ...], Dict[str, Any]] = {}
    order: List[Tuple[str, ...]] = []

    for page in pdf.pages:
        for table in page.extract_tables():
            rows = [[re.sub(r"\s+", " ", str(c or "")).strip() for c in r] for r in table if any(str(c or "").strip() for c in r)]
            if len(rows) < 2:
                continue
            raw_hdr, body = rows[0], rows[1:]
            cols = dedupe_table_headers(raw_hdr)
            sig = tuple(_norm_tok(c) for c in cols)
            if sig not in grouped:
                grouped[sig] = {"cols": cols, "raw_hdr": raw_hdr, "rows": [], "pages": []}
                order.append(sig)
            for r in body:
                if r == raw_hdr:
                    continue
                if len(r) < len(cols):
                    r = r + [""] * (len(cols) - len(r))
                elif len(r) > len(cols):
                    r = r[: len(cols)]
                grouped[sig]["rows"].append(r)
                grouped[sig]["pages"].append(page.page_number)

    candidates: List[ExtractedTableCandidate] = []
    for sig in order:
        entry = grouped[sig]
        if not entry["rows"]:
            continue
        p_cols, p_rows, p_pages, p_confs = _postprocess_extracted_table(
            entry["cols"], entry["rows"], entry["pages"], [1.0] * len(entry["rows"])
        )
        score = _score_table_candidate(p_cols, p_rows)
        df = pd.DataFrame(p_rows, columns=p_cols, dtype=str).replace("", pd.NA)
        df.attrs["source_pages"] = p_pages
        candidates.append(
            ExtractedTableCandidate(
                table_index=len(candidates),
                pages=p_pages,
                score=score,
                columns=p_cols,
                dataframe=df,
                extraction_method="pdf_ruled",
                header_confidence=1.0,
                cell_confidences=p_confs,
            )
        )
    return candidates


def extract_pdf_layout_and_headers(
    source: str | Path | bytes | BinaryIO,
) -> Tuple[List[ExtractedTableCandidate], Dict[str, ExtractedFieldProvenance], List[Tuple[int, str]], bool, bool]:
    """Extract ruled + borderless layout tables and document headers from a text PDF.

    Returns ``(ranked_candidates, header_fields, pages_text, is_scanned_no_text, has_images)``.
    """
    try:
        import pdfplumber
    except ImportError as exc:
        raise ValueError("PDF import needs the optional extra: pip install 'tonoplast[pdf]'") from exc

    stream: Any
    if isinstance(source, bytes):
        stream = BytesIO(source)
    else:
        stream = source
        if hasattr(stream, "seek"):
            stream.seek(0)

    max_pages = _resolve_max_pdf_pages()
    words_by_page: Dict[int, List[LayoutWord]] = {}
    pages_text: List[Tuple[int, str]] = []
    total_words = 0
    total_images = 0

    with pdfplumber.open(stream) as pdf:
        if len(pdf.pages) > max_pages:
            raise ValueError(
                f"PDF contains {len(pdf.pages)} pages, exceeding TONOPLAST_MAX_PDF_PAGES={max_pages} safety limit."
            )
        ruled_candidates = _extract_ruled_candidates_from_pdf(pdf)

        for page in pdf.pages:
            total_images += len(page.images)
            raw_words = page.extract_words(x_tolerance=2, y_tolerance=3, keep_blank_chars=False) or []
            # Tight-kerning PDFs (e.g. symtrax) sometimes concatenate adjacent tokens at x_tolerance=2.
            if raw_words and any(len(str(w.get("text", ""))) > 34 for w in raw_words):
                tight_words = page.extract_words(x_tolerance=1.2, y_tolerance=3, keep_blank_chars=False) or []
                if len(tight_words) > len(raw_words):
                    raw_words = tight_words

            total_words += len(raw_words)
            upright_count = sum(1 for w in raw_words if w.get("upright", True))
            filter_non_upright = upright_count > max(5, int(0.7 * len(raw_words)))
            words_by_page[page.page_number] = [
                LayoutWord(
                    text=str(w["text"]),
                    x0=float(w["x0"]),
                    top=float(w["top"]),
                    x1=float(w["x1"]),
                    bottom=float(w["bottom"]),
                    page=int(page.page_number),
                    confidence=1.0,
                )
                for w in raw_words
                if str(w.get("text", "")).strip() and (not filter_non_upright or w.get("upright", True))
            ]
            txt = page.extract_text(x_tolerance=3.5) or page.extract_text(layout=True) or ""
            pages_text.append((int(page.page_number), txt))

    is_scanned_no_text = total_words < 5
    has_images = total_images > 0
    layout_candidates = extract_layout_table_candidates(words_by_page)

    all_candidates = ruled_candidates + layout_candidates
    all_candidates.sort(key=lambda c: (c.score, len(c.dataframe), len(c.columns)), reverse=True)
    for idx, cand in enumerate(all_candidates):
        cand.table_index = idx

    headers = extract_header_metadata(pages_text, default_confidence=0.92)
    return all_candidates, headers, pages_text, is_scanned_no_text, has_images
