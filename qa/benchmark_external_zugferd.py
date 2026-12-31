"""External Benchmark C: ZUGFeRD / Factur-X Hybrid B2B PDF Invoice Corpus.

Tests Tonoplast's layout-aware PDF extractor and hybrid e-invoice XML parser
against real-world and test EU electronic invoice PDFs in ZUGFeRD/corpus.
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import time

from tonoplast.ingestion import load_tabular_file, validate_and_prepare_table


DEFAULT_CORPUS = (
    Path(__file__).resolve().parent
    / "external_benchmarks"
    / "downloads"
    / "zugferd_corpus"
)


def run_benchmark(
    corpus_dir: Path = DEFAULT_CORPUS,
    *,
    extraction_mode: str = "auto",
) -> dict:
    if not corpus_dir.exists():
        raise FileNotFoundError(f"ZUGFeRD corpus not found at {corpus_dir}")

    pdfs = sorted(corpus_dir.rglob("*.pdf"))
    extracted = 0
    valid_invoices = 0
    no_tables = 0
    other_errors = 0
    total_rows = 0
    xml_visual_mismatches = 0
    folder_stats: Counter[str] = Counter()
    error_samples: list[dict[str, str]] = []
    success_samples: list[dict] = []

    t0 = time.perf_counter()
    for pdf_path in pdfs:
        rel = str(pdf_path.relative_to(corpus_dir))
        bucket = rel.split("\\")[0].split("/")[0]
        try:
            df = load_tabular_file(pdf_path, extraction_mode=extraction_mode)
            extracted += 1
            total_rows += len(df)
            folder_stats[f"{bucket}:extracted"] += 1

            intake_meta = df.attrs.get("intake_meta", {}) or {}
            if intake_meta.get("xml_visual_discrepancies"):
                xml_visual_mismatches += 1

            rep = validate_and_prepare_table(df, "SUPPLIER_INVOICES")
            if rep.is_valid:
                valid_invoices += 1
                folder_stats[f"{bucket}:valid_supplier_invoice"] += 1
            else:
                folder_stats[f"{bucket}:missing_required"] += 1

            if len(success_samples) < 8:
                success_samples.append(
                    {
                        "file": rel,
                        "method": intake_meta.get("extraction_method"),
                        "rows": len(df),
                        "columns": list(df.columns)[:8],
                        "valid_invoice": rep.is_valid,
                    }
                )
        except Exception as exc:
            msg = str(exc)
            if "No tables found in PDF" in msg:
                no_tables += 1
                folder_stats[f"{bucket}:no_tables"] += 1
            else:
                other_errors += 1
                folder_stats[f"{bucket}:error"] += 1
                if len(error_samples) < 8:
                    error_samples.append({"file": rel, "error": msg})
    elapsed_s = round(time.perf_counter() - t0, 3)

    return {
        "dataset": "ZUGFeRD / Factur-X Hybrid PDF Invoice Corpus",
        "source_url": "https://github.com/ZUGFeRD/corpus",
        "extraction_mode": extraction_mode,
        "total_pdfs": len(pdfs),
        "tables_extracted_count": extracted,
        "extraction_rate_pct": round(100.0 * extracted / max(1, len(pdfs)), 2),
        "valid_supplier_invoices_count": valid_invoices,
        "valid_invoice_rate_pct": round(100.0 * valid_invoices / max(1, len(pdfs)), 2),
        "xml_visual_mismatch_count": xml_visual_mismatches,
        "no_tables_count": no_tables,
        "other_errors_count": other_errors,
        "total_extracted_rows": total_rows,
        "elapsed_seconds": elapsed_s,
        "by_folder": dict(sorted(folder_stats.items())),
        "success_samples": success_samples,
        "error_samples": error_samples,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--mode", choices=("auto", "layout", "xml"), default="auto")
    args = parser.parse_args()
    print(json.dumps(run_benchmark(args.dir, extraction_mode=args.mode), indent=2))
