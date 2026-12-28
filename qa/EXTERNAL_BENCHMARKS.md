# External Third-Party Dataset Benchmarks (`v0.3.7`)

> **Truthfulness Policy:** Every benchmark below was executed locally inside Tonoplast (`v0.3.7`) against **public, independently published third-party datasets**—not paying customer deployments and not synthetic fixtures authored by Tonoplast.

---

## Summary Matrix

| Benchmark Dataset | Domain & Provenance | Scale Evaluated | Verified Tonoplast Outcome | Known Scope / Limits Observed |
| :--- | :--- | :--- | :--- | :--- |
| **BPI Challenge 2019** (`DOI: 10.4121/uuid:d06aff4b-79f0-45e6-8ec8-e19730c248f1`, CC BY 4.0 `5,000`-item sample) | Real anonymized SAP Procure-to-Pay log from a multinational coatings manufacturer | `5,000` PO items (`32,686` log events); `4,678` 3-way items (`4,373` GRNs, `4,182` invoices) | Reconciled in **`1.74s`**; caught **`57/57` (`100%`)** excess/unreceipted invoices (`36` excess receipts + `17` cleared without GR + `4` invoiced without GR); **`0` false positives** across `4,125` clean items | Log values are linearly scaled and lack physical pack UOMs (`BOX`/`MT`), so matching runs on normalized count units (`1` unit per net GR/IR event) |
| **City of Austin Commodity POs** (`data.austintexas.gov/d/3ebq-e9iz`) | Real public US municipal procurement line-item CSV (`2009–2026`) | **`324,415`** PO rows (`169,591` POs, `5,797` vendors, `11,099` commodity codes) | Loaded, validated & ingested into DuckDB in **`3.63s`**; **`7/7` (`100%`)** core PO headers auto-mapped via YAML packs; **`98.92%`** UOM row coverage (`40` of `67` non-empty UOM codes); **`0`** invalid `MM/DD/YYYY` dates | Public PO export includes `111,397` lump-sum/blank-UOM service rows and no companion GRN/invoice feed |
| **ZUGFeRD / Factur-X Corpus** (`github.com/ZUGFeRD/corpus`) | Real & test EU electronic PDF/A B2B invoices (`ZUGFeRDv1`, `ZUGFeRDv2`, `XML-Rechnung`, `unstructured`) | **`151`** PDF invoices | Extracted **`79/151` (`52.32%`, `793` rows, `0` crashes)** ruled-table PDFs verbatim in **`15.53s`** via `tonoplast[pdf]` | **`72/151`** borderless/stylesheet PDFs returned `"No tables found in PDF"` instead of mangling text columns (awaiting optional layout/OCR support in Phase 1) |

---

## Gaps Surfaced & Fixed During Verification

Running Tonoplast against City of Austin (`3ebq-e9iz`) and BPI Challenge 2019 exposed four genuine ingestion/rule gaps that were fixed and regression-tested in `tests/test_external_benchmarks.py`:

1. **False "omitted" warning on present columns with nulls (`loader.py`):** Mapped optional columns (`unit_price`) containing blank cells previously emitted `"Column 'unit_price' omitted — defaulted to 0.0."`. Fixed to accurately report `"Column 'unit_price' contained N empty/NA value(s) — defaulted to 0.0."`.
2. **Real-world PO auto-mapping (`rules/00_core_tables.yml`):** Added `vendor_code`/`vendor_no`, `commodity_code`/`commodity`, `unit_of_measure`/`uom_code`, and `po_date`/`award_date` to `PURCHASE_ORDER_LINES`, raising zero-config Austin header auto-mapping from **`3/7` (`42.9%`)** to **`7/7` (`100%`)**.
3. **Industrial UOM synonym & conversion coverage (`rules/10_uom_synonyms.yml`, `harmonizer.py`):** Added `DZ -> DZN`, `CART -> CTN`, `RL`/`ROLLS -> ROLL`, `GAL`/`GALLON`, `QT`/`QUART`, `FT`/`FEET`, `YD`/`YARD`, `BTL`, `DRUM`, `CAN`, `SACK`, `PAIL`, `KIT`, `CYL`, `SHT`, `TUBE`, `REAM`, plus deterministic `GAL`/`QT <-> LTR` and `FT`/`YD <-> MTR` conversions—raising Austin non-empty UOM row recognition from **`93.43%` (`17` codes)** to **`98.92%` (`40` codes)**.
4. **Strict ruled-table PDF guardrail verified (`loader.py`):** Kept `pdfplumber` strictly deterministic (`lines` strategy) after testing `"text"` strategy on borderless ZUGFeRDv2 invoices showed word-splitting fragmentation.

---

## How to Reproduce Locally

```bash
# Run offline unit regressions derived from these benchmarks (no external download needed)
pytest -v tests/test_external_benchmarks.py

# Re-run full benchmarks against downloaded local copies in qa/external_benchmarks/downloads/
python qa/benchmark_external_bpic2019.py
python qa/benchmark_external_austin.py
python qa/benchmark_external_zugferd.py
```
