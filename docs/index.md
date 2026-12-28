# Tonoplast

**Tonoplast** is an open-core reconciliation engine that turns messy supplier, inventory, and dispatch spreadsheets into verified stock truth, prevented shortages, and recovered cash—without an ERP overhaul.

Powered by embedded **DuckDB** columnar SQL, deterministic Python UOM/SKU/date harmonization UDFs, and a sequential local **SHA-256 override log**, Tonoplast reconciles CSV and Excel sheets on your local machine or server with zero external ETL servers.

> **Local-First Quickstart (Zero Cloud Upload):** Install from PyPI (`pip install "tonoplast[desktop]" && tonoplast desktop`) or inspect the **[3-Way AP & Shortage Case Study](case-studies/3-way-ap-and-shortage-recovery.md)**.

---

## What Tonoplast Solves

1. **Unmatched POs & Dispatch Exceptions**: Surfaces `UNMATCHED_PO`, `SHORT_AGAINST_PO`, `INVALID_OR_MISSING_ETA`, `SKU_REVIEW_REQUIRED`, and duplicates cleanly instead of silently dropping unlinked ASNs.
2. **Supplier SKU Drift & Packaging Mismatches**: Maps uploaded vendor SKU aliases and converts `BOX_100`, `PK_50`, `CRATE_40`, `BAG_250`, `DZN`, and `MT` ↔ `KG` ↔ `EA` quantities deterministically inside DuckDB.
3. **Phantom Warehouse Inventory (`True ATP`)**: Deducts unpickable allocations, physical cycle-count variance, and QA holds (`ATP = max(0, Q_wms - Q_allocated - Q_hold)`).
4. **Multi-Level BOM, 3-Way AP Audit & 6-Sheet Excel Export**: Traces component deficits across arbitrary BOM depths (`WITH RECURSIVE`), blocks `RATE_ABOVE_PO` / `INVOICE_EXCEEDS_GRN` / `DUPLICATE_INVOICE` overbilling in `vw_ap_three_way_reconciliation`, and exports a currency-neutral `.xlsx` Reconciliation Pack (`GET /api/v1/export/reconciliation`).

---

## Live Preview

### Dispatch Exception Queue & 3-Way AP Cash Defense (`:8000`)
Surfaces unmatched purchase orders, SKU/UOM conversions, short shipments, and duplicate notices alongside physical warehouse True ATP, BOM shortages, and pre-payment 3-way AP invoice audits:

![Tonoplast Operational Dispatch Exception Queue](assets/screenshots/cockpit-triage.png)

![Tonoplast 3-Way AP Cash Defense](assets/screenshots/cockpit-ap-audit.png)

### Exported 6-Sheet Reconciliation Workbook (`tonoplast_reconciliation_pack.xlsx`)
Download the currency-neutral 6-sheet audit pack (`Executive_Summary`, `ASN_Reconciliation`, `True_ATP_&_Phantom_Stock`, `BOM_Starvation_Risks`, `AP_3Way_Reconciliation`, `SHA256_Audit_Ledger`) directly from the UI or `GET /api/v1/export/reconciliation`:

![Tonoplast Exported 6-Sheet Excel Reconciliation Pack](assets/screenshots/reconciliation-workbook.png)

---

## Verified Benchmarks & Offline Pilot Audit

- **BPI Challenge 2019 (Real SAP P2P, 5,000-item CC BY 4.0 sample):** `4,678` 3-way items reconciled in `1.74s`; caught `57/57` (`100%`) excess/unreceipted invoices with `0` false flags across `4,125` clean matches.
- **City of Austin Commodity POs (`3ebq-e9iz`):** `324,415` real PO rows ingested into DuckDB in `3.63s`; `7/7` core PO headers auto-mapped, `98.92%` UOM row coverage (`40` real UOM codes).
- **ZUGFeRD/Factur-X Corpus:** `79/151` ruled-table B2B PDF invoices (`793` rows, `0` crashes in `15.53s`) extracted verbatim via `tonoplast[pdf]`.
- **QA Scale & Privacy (`v0.3.7`):** `1,000,000` rows in `30.05s` (`1.17s` recursive BOM), `F1 = 1.00` chaos matching, `0` non-loopback network calls.
- **Want a 15-Minute Offline Pilot Audit?** Keep all data on your laptop and request a guided walkthrough in [GitHub Discussions](https://github.com/tonoplast-labs/tonoplast/discussions/new?category=q-a&title=15-Min+Offline+Pilot+Audit+Request) or on [LinkedIn](https://www.linkedin.com/company/tonoplast/).

---

## 2-Minute Quickstart

```bash
# Run with Docker Compose (Cockpit UI on :8000, Swagger API on :8000/docs)
docker compose up -d

# Or pull the prebuilt image from GitHub Container Registry
docker pull ghcr.io/tonoplast-labs/tonoplast:latest
```

To boot cleanly on your own spreadsheets with zero synthetic demo data:

```bash
TONOPLAST_DEMO_MODE=false docker compose up -d
```

See the [Run & Operations Guide](run-guide.md) for local Python execution, blank starter templates, and API security flags.

---

## Problem-First Guides & Case Study

- **[Case Study: Blocking 30.5% Invoice Overbilling & Clearing False Production Halts](case-studies/3-way-ap-and-shortage-recovery.md)** *(Reproducible 3-Way AP & True ATP benchmark)*
- [How to Fix Supplier SKU & UOM Drift in Spreadsheets](guides/sku-uom-harmonization.md)
- [True ATP: Catching Phantom Inventory Between ERP Book Counts & WMS Bins](guides/true-atp-phantom-stock.md)
- [Multi-Level Recursive BOM Starvation & What-If Modeling in DuckDB](guides/bom-starvation-sql.md)
- [Reconciling SAP, TallyPrime & Zoho CSV Exports Without Overhauling Your ERP](guides/spreadsheet-erp-reconciliation.md)
- [FAQ & Comparison (Excel Macros vs. Tonoplast vs. Heavy ERP)](faq-and-comparison.md)

---

## Technical Reference

- [Canonical Schemas & Column Aliases](reference/schemas.md)
- [REST API Reference (`/api/v1/*`)](reference/rest-api.md)
- [Python SDK & Open Core Plugins (`tonoplast.plugins`)](reference/python-and-plugins.md)
- [Benchmarks & Scalability](reference/benchmarks.md)

---

## AI & Machine-Readable Index

AI assistants and coding agents can read the compact index at [`llms.txt`](llms.txt) or the full technical specification at [`llms-full.txt`](llms-full.txt).

---

## Support the Project

If Tonoplast saves your team reconciliation hours, consider [starring the repository on GitHub](https://github.com/tonoplast-labs/tonoplast) — it helps other operations engineers and contributors discover the project.
