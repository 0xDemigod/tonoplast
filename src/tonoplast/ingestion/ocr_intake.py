"""Local-first OCR intake for scanned PDFs and mobile/WhatsApp quote photos.

Preprocesses uploaded images or rasterized PDF pages locally via Pillow/pypdfium2,
runs RapidOCR (ONNX CPU) or optional Tesseract OCR with zero external network calls,
deskews detected bounding boxes, and feeds unified LayoutWord tokens into
``pdf_layout.extract_layout_table_candidates``.
"""

from __future__ import annotations

from io import BytesIO
import math
import os
from pathlib import Path
import re
import statistics
import threading
from typing import Any, BinaryIO, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from tonoplast.ingestion.doc_intake import (
    ExtractedFieldProvenance,
    ExtractedTableCandidate,
    LayoutWord,
    extract_header_metadata,
)
from tonoplast.ingestion.pdf_layout import (
    _resolve_max_pdf_pages,
    extract_layout_table_candidates,
)

IMAGE_SUFFIXES: Tuple[str, ...] = (".png", ".jpg", ".jpeg", ".webp", ".tiff", ".tif", ".bmp")
_MAX_IMAGE_PIXELS = 40_000_000
_MIN_OCR_CONFIDENCE_WARN = 0.75

_OCR_LOCK = threading.Lock()
_RAPIDOCR_ENGINE: Any = None


def is_image_filename(name: str) -> bool:
    return name.lower().endswith(IMAGE_SUFFIXES)


def _get_rapidocr_engine() -> Any:
    global _RAPIDOCR_ENGINE
    with _OCR_LOCK:
        if _RAPIDOCR_ENGINE is None:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore[import-not-found]

            _RAPIDOCR_ENGINE = RapidOCR()
        return _RAPIDOCR_ENGINE


def _ocr_with_rapidocr(image_rgb: Any) -> List[Tuple[List[List[float]], str, float]]:
    engine = _get_rapidocr_engine()
    arr = np.asarray(image_rgb)
    result, _ = engine(arr)
    if not result:
        return []
    out: List[Tuple[List[List[float]], str, float]] = []
    for item in result:
        if len(item) < 3:
            continue
        box, text, score = item[0], str(item[1] or "").strip(), float(item[2] or 0.0)
        if text:
            out.append((box, text, score))
    return out


def _ocr_with_tesseract(image_rgb: Any) -> List[Tuple[List[List[float]], str, float]]:
    import pytesseract  # type: ignore[import-not-found]

    data = pytesseract.image_to_data(image_rgb, output_type=pytesseract.Output.DICT)
    n = len(data.get("text", []))
    out: List[Tuple[List[List[float]], str, float]] = []
    for i in range(n):
        txt = str(data["text"][i] or "").strip()
        if not txt:
            continue
        conf_raw = float(data["conf"][i])
        conf = max(0.0, min(1.0, conf_raw / 100.0)) if conf_raw >= 0 else 0.5
        x = float(data["left"][i])
        y = float(data["top"][i])
        w = float(data["width"][i])
        h = float(data["height"][i])
        box = [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]
        out.append((box, txt, conf))
    return out


def run_local_ocr_engine(image_rgb: Any) -> Tuple[List[Tuple[List[List[float]], str, float]], str]:
    """Run available local OCR backend (RapidOCR ONNX preferred, Tesseract fallback)."""
    try:
        return _ocr_with_rapidocr(image_rgb), "rapidocr"
    except ImportError:
        pass
    try:
        return _ocr_with_tesseract(image_rgb), "pytesseract"
    except ImportError as exc:
        raise ValueError(
            "Image/scanned-PDF OCR needs the optional extra: pip install 'tonoplast[ocr]' "
            "(or install Tesseract OCR + pytesseract)."
        ) from exc


def preprocess_image_for_ocr(raw_bytes: bytes) -> Tuple[Any, int, int]:
    """Load, verify decompression limits, fix EXIF orientation, and enhance contrast for OCR."""
    try:
        from PIL import Image, ImageFilter, ImageOps
    except ImportError as exc:
        raise ValueError(
            "Image OCR preprocessing needs Pillow: pip install 'tonoplast[ocr]'"
        ) from exc

    prev_max = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = _MAX_IMAGE_PIXELS
    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            w, h = img.size
            if w <= 0 or h <= 0 or (w * h) > _MAX_IMAGE_PIXELS:
                raise ValueError("Uploaded image dimensions exceed safe pixel limit.")
            oriented = ImageOps.exif_transpose(img).convert("RGB")
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Unsupported or corrupt image file: {exc}") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = prev_max

    w, h = oriented.size
    if min(w, h) < 900:
        scale = min(2.0, 1200.0 / max(1, min(w, h)))
        oriented = oriented.resize((int(w * scale), int(h * scale)), Image.Resampling.BICUBIC)
        oriented = oriented.filter(ImageFilter.UnsharpMask(radius=1.2, percent=120, threshold=3))

    # Gentle autocontrast improves WhatsApp photos with dim lighting or shadows
    enhanced = ImageOps.autocontrast(oriented, cutoff=1)
    return enhanced, enhanced.size[0], enhanced.size[1]


def render_pdf_pages_for_ocr(
    source: str | Path | bytes | BinaryIO,
    max_pages: int | None = None,
) -> List[Tuple[int, Any, int, int]]:
    """Render PDF pages locally using pypdfium2 for scanned/image-only PDFs."""
    try:
        import pypdfium2 as pdfium  # type: ignore[import-not-found]
        from PIL import ImageOps
    except ImportError as exc:
        raise ValueError(
            "Scanned PDF OCR needs pypdfium2 and Pillow: pip install 'tonoplast[ocr]'"
        ) from exc

    limit = max_pages if max_pages is not None else _resolve_max_pdf_pages()
    if isinstance(source, bytes):
        pdf = pdfium.PdfDocument(source)
    elif isinstance(source, (str, Path)):
        pdf = pdfium.PdfDocument(str(source))
    else:
        if hasattr(source, "seek"):
            source.seek(0)
        pdf = pdfium.PdfDocument(source.read())

    rendered: List[Tuple[int, Any, int, int]] = []
    try:
        n_pages = len(pdf)
        if n_pages > limit:
            raise ValueError(
                f"PDF contains {n_pages} pages, exceeding TONOPLAST_MAX_PDF_PAGES={limit} safety limit."
            )
        for idx in range(n_pages):
            page = pdf[idx]
            try:
                width_pt, height_pt = page.get_size()
                max_dim = max(width_pt, height_pt, 1.0)
                scale = min(2.5, 2400.0 / max_dim)
                bitmap = page.render(scale=max(1.5, scale))
                pil_img = bitmap.to_pil().convert("RGB")
                pil_img = ImageOps.autocontrast(pil_img, cutoff=1)
                rendered.append((idx + 1, pil_img, pil_img.size[0], pil_img.size[1]))
            finally:
                page.close()
    finally:
        pdf.close()
    return rendered


def _ocr_detections_to_words(
    detections: Sequence[Tuple[List[List[float]], str, float]],
    page_num: int,
    img_w: int,
    img_h: int,
) -> Tuple[List[LayoutWord], str]:
    """Convert polygon OCR boxes into deskewed LayoutWords and reconstructed page text."""
    if not detections:
        return [], ""

    # Estimate global tilt angle from wide detections (width >= 2.5 * height)
    slopes: List[float] = []
    for box, _, _ in detections:
        if len(box) < 2:
            continue
        dx = float(box[1][0]) - float(box[0][0])
        dy = float(box[1][1]) - float(box[0][1])
        h_box = max(1.0, abs(float(box[3][1]) - float(box[0][1]))) if len(box) >= 4 else 10.0
        if dx > max(20.0, 2.5 * h_box):
            slopes.append(dy / dx)

    angle = 0.0
    if len(slopes) >= 2:
        med_slope = statistics.median(slopes)
        if 0.005 < abs(med_slope) < 0.25:
            angle = -math.atan(med_slope)

    cx_img, cy_img = img_w / 2.0, img_h / 2.0
    cos_a, sin_a = math.cos(angle), math.sin(angle)

    def _rot(px: float, py: float) -> Tuple[float, float]:
        if angle == 0.0:
            return px, py
        tx, ty = px - cx_img, py - cy_img
        return tx * cos_a - ty * sin_a + cx_img, tx * sin_a + ty * cos_a + cy_img

    words: List[LayoutWord] = []
    for box, text, conf in detections:
        pts = [_rot(float(pt[0]), float(pt[1])) for pt in box]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x0, x1 = min(xs), max(xs)
        top, bottom = min(ys), max(ys)
        clean_text = text.strip()
        if not clean_text:
            continue

        # Split multi-word OCR detections on whitespace proportionally so column-wise
        # tokens (e.g. "Ball Bearing 6204 10" or "BOX_100 2500.00") get distinct X coordinates.
        if re.search(r"\s+", clean_text) and (x1 - x0) > 20.0:
            total_len = max(1, len(clean_text))
            for m in re.finditer(r"\S+", clean_text):
                seg = m.group(0).strip()
                if not seg:
                    continue
                seg_x0 = x0 + (m.start() / total_len) * (x1 - x0)
                seg_x1 = x0 + (m.end() / total_len) * (x1 - x0)
                words.append(
                    LayoutWord(
                        text=seg,
                        x0=seg_x0,
                        top=top,
                        x1=seg_x1,
                        bottom=bottom,
                        page=page_num,
                        confidence=float(conf),
                    )
                )
        else:
            words.append(
                LayoutWord(
                    text=clean_text,
                    x0=x0,
                    top=top,
                    x1=x1,
                    bottom=bottom,
                    page=page_num,
                    confidence=float(conf),
                )
            )

    # Reconstruct readable text sorted top-to-bottom, left-to-right for header extraction
    from tonoplast.ingestion.pdf_layout import _group_words_into_lines

    lines = _group_words_into_lines(words)
    page_text = "\n".join(" ".join(w.text for w in ln) for ln in lines)
    return words, page_text


def extract_ocr_layout_and_headers(
    pages_images: Sequence[Tuple[int, Any, int, int]],
    *,
    ocr_runner: Optional[Callable[[Any], Tuple[List[Tuple[List[List[float]], str, float]], str]]] = None,
) -> Tuple[List[ExtractedTableCandidate], Dict[str, ExtractedFieldProvenance], List[Tuple[int, str]], float, List[str], str]:
    """Run local OCR across images/rendered pages and reconstruct tables + header fields."""
    runner = ocr_runner or run_local_ocr_engine
    words_by_page: Dict[int, List[LayoutWord]] = {}
    pages_text: List[Tuple[int, str]] = []
    all_confs: List[float] = []
    backends_used: set[str] = set()
    warnings: List[str] = []

    for page_num, pil_img, img_w, img_h in pages_images:
        detections, backend = runner(pil_img)
        backends_used.add(backend)
        words, txt = _ocr_detections_to_words(detections, page_num, img_w, img_h)
        words_by_page[page_num] = words
        pages_text.append((page_num, txt))
        all_confs.extend(w.confidence for w in words)

    candidates = extract_layout_table_candidates(words_by_page)
    for cand in candidates:
        cand.extraction_method = "ocr_layout"
        if cand.cell_confidences:
            cand.header_confidence = sum(cand.cell_confidences) / len(cand.cell_confidences)

    candidates.sort(key=lambda c: (c.score, len(c.dataframe), len(c.columns)), reverse=True)
    for idx, cand in enumerate(candidates):
        cand.table_index = idx

    avg_conf = (sum(all_confs) / len(all_confs)) if all_confs else 0.0
    if all_confs and min(all_confs) < _MIN_OCR_CONFIDENCE_WARN:
        low_cnt = sum(1 for c in all_confs if c < _MIN_OCR_CONFIDENCE_WARN)
        warnings.append(
            f"LOW_OCR_CONFIDENCE: {low_cnt} OCR token(s) scored below {_MIN_OCR_CONFIDENCE_WARN:.0%} "
            f"(avg {avg_conf:.1%}). Review extracted quantities/SKUs before committing."
        )

    headers = extract_header_metadata(pages_text, default_confidence=round(avg_conf or 0.75, 3))
    backend_tag = ",".join(sorted(backends_used)) or "ocr"
    return candidates, headers, pages_text, avg_conf, warnings, backend_tag


def extract_from_image_bytes(
    raw_bytes: bytes,
    *,
    ocr_runner: Optional[Callable[[Any], Tuple[List[Tuple[List[List[float]], str, float]], str]]] = None,
) -> Tuple[List[ExtractedTableCandidate], Dict[str, ExtractedFieldProvenance], List[Tuple[int, str]], float, List[str], str]:
    """Preprocess an uploaded photo/scan and extract layout tables + header metadata."""
    pil_img, w, h = preprocess_image_for_ocr(raw_bytes)
    return extract_ocr_layout_and_headers([(1, pil_img, w, h)], ocr_runner=ocr_runner)
