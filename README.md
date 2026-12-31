<h1 align="center">Tonoplast</h1>

<div align="center">
  <br>
  <img src="assets/logo.png" alt="Tonoplast Logo" width="110" />
  <br><br>
  <p><b>Open-Core Operational Reconciliation, SKU/UOM Harmonization, True ATP &amp; 3-Way AP Audit Engine</b></p>
  <p><i>Turn messy supplier, warehouse, BOM, and invoice spreadsheets into verified stock truth, prevented line stoppages, and blocked overbilling — 100% locally on your machine.</i></p>
  <p>
    <a href="https://pypi.org/project/tonoplast/"><img src="https://img.shields.io/pypi/v/tonoplast?color=2F6B4F&label=PyPI" alt="PyPI" /></a>
    <a href="https://github.com/tonoplast-labs/tonoplast/actions/workflows/ci.yml"><img src="https://github.com/tonoplast-labs/tonoplast/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2F6B4F.svg" alt="MIT License" /></a>
    <a href="https://github.com/tonoplast-labs/tonoplast/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22"><img src="https://img.shields.io/github/issues/tonoplast-labs/tonoplast/good%20first%20issue?label=good%20first%20issues&color=2F6B4F" alt="Good First Issues" /></a>
    <a href="https://github.com/tonoplast-labs/tonoplast/stargazers"><img src="https://img.shields.io/github/stars/tonoplast-labs/tonoplast?style=social" alt="GitHub Stars" /></a>
  </p>
  <p>
    <a href="https://tonoplast-labs.github.io/tonoplast/"><b>Documentation</b></a> &nbsp;|&nbsp;
    <a href="docs/run-guide.md"><b>Quickstart &amp; Run Guide</b></a> &nbsp;|&nbsp;
    <a href="docs/case-studies/3-way-ap-and-shortage-recovery.md"><b>Case Study</b></a> &nbsp;|&nbsp;
    <a href="ROADMAP.md"><b>Roadmap</b></a> &nbsp;|&nbsp;
    <a href="CONTRIBUTING.md"><b>1st Contribution Guide</b></a> &nbsp;|&nbsp;
    <a href="https://pypi.org/project/tonoplast/"><b>PyPI</b></a> &nbsp;|&nbsp;
    <a href="LICENSE"><b>MIT License</b></a>
  </p>
  <p>
    <b>Try in 30 Seconds (Zero Cloud Upload):</b> <code>pip install "tonoplast[desktop]" &amp;&amp; tonoplast desktop --demo</code><br>
    <b>Standalone Desktop App (No Python Needed):</b>
    <a href="https://github.com/tonoplast-labs/tonoplast/releases/latest/download/tonoplast-desktop-windows-x64-setup.exe"><b>Download Windows Installer (.exe)</b></a> &nbsp;|&nbsp;
    <a href="https://github.com/tonoplast-labs/tonoplast/releases/latest/download/tonoplast-desktop-macos.dmg"><b>Download macOS (.dmg)</b></a>
  </p>
</div>

<div align="center">
  <img src="assets/screenshots/tonoplast-demo.gif" alt="Tonoplast 30-second walkthrough: import messy CSV, auto-map columns, approve exception to SHA-256 ledger, inspect True ATP & 3-Way AP audit, export 6-sheet Excel pack" width="880" />
</div>

---

## What Is Tonoplast & Why Does It Exist?

Supply chain, procurement, warehouse, and finance teams run on spreadsheets exported from ERPs (SAP, TallyPrime, Zoho, Odoo, NetSuite, Dynamics 365), marketplaces (Shopify, Amazon FBA, quick-commerce), and vendor emails. Tonoplast solves **Enterprise Boundary Integrity**—the operational and cash breakdowns that happen whenever materials, orders, invoices, or payments cross between your books and external counterparties:

- **Cross-Enterprise Dialect Mismatch**: Your PO orders `1,000 EA`, while the supplier's dispatch notice (ASN) says `10 BOX_100` or `0.5 MT`. Vendors send `VND-BRG-4410-A` instead of `BRG-4410`, transpose digits (`4410` vs `4140`), or mix `DD/MM/YYYY`, `MM/DD/YYYY`, and Excel date serials.
- **Phantom Inventory**: Your ERP says `500` units are on hand, while `180` are allocated to work orders and `120` sit in QA hold—leaving only `200` usable (**True ATP**).
- **Cascade Order & Production Starvation**: One missing low-cost fastener can halt an assembly line, yet flat spreadsheets fail to trace shortages across multi-level Bills of Materials (BOMs).
- **Pre-Payment Vendor Overbilling**: Accounts Payable risks paying duplicate bills, unit rates above contracted POs, or quantities exceeding what the warehouse physically received (`GRN`).

Rigid ERP gates either **quarantine valid shipments** (triggering false production-halt alarms) or **silently let bad data pass** until lines stop or cash leaks out.

### Our Goal

**Tonoplast** is an **open, local-first, deterministic boundary integrity engine** sitting between messy external exports and internal decisions—keeping sensitive vendor pricing, margins, and invoices strictly on your machine in embedded **DuckDB** SQL rather than forcing cloud uploads or an ERP overhaul.

Our guiding engineering rule is **deterministic-edge reconciliation**:
1. **Never fabricate inventory, prices, or dates.** Every missing field, ambiguous SKU, or unlinked PO is surfaced as an explicit, inspectable exception.
2. **Keep every calculation reproducible and auditable.** Harmonization, True ATP, recursive BOM explosions, and 3-Way AP audits execute in **DuckDB** SQL + Python UDFs, backed by a sequential **SHA-256 override ledger**.
3. **Make real-world rules community-extensible.** Column aliases, UOM synonyms, and reason codes live in Git-versioned YAML packs ([`src/tonoplast/rules/`](src/tonoplast/rules/)) so anyone can add support for a new ERP, marketplace, or edge case.

> See the [Boundary Integrity Map (`ROADMAP.md`)](ROADMAP.md#core-business-problems-solved-boundary-integrity-map) for live vs. upcoming **Pre-PO Quote Normalization**, **Quick-Commerce (`Blinkit` / `Zepto` / `Instamart`) Deduction Recovery**, **Cross-Order Pegging**, and **Dead-Stock Capital** tracks.
>
> Want to help shape Tonoplast? **Don't wait for a pre-written `good first issue`.** If you spot a real bug, missing ERP/marketplace export format, UOM/date edge case, UI improvement, or missing test and open a valid issue, **you get assigned without question**. See [Contributing](#contribute--raise-an-issue-get-assigned-immediately) below.

---

## How Tonoplast Works End-to-End

Tonoplast ships as a single local application (**FastAPI REST API + React Cockpit SPA + CLI + optional native desktop window**) backed by embedded DuckDB:

| Stage | What Happens | Where in UI / API / Code |
| :--- | :--- | :--- |
| **1. Ingest & Auto-Map** | Upload `.csv`, `.xlsx`/`.xlsm`, or ruled-table `.pdf` files (`tonoplast[pdf]`; legacy binary `.xls` is explicitly rejected with conversion guidance). Headers auto-map via YAML rule packs (`SAP`, `Tally`, `Zoho`, `Odoo`, `NetSuite`, `Dynamics 365`, `Shopify`, `Amazon FBA`, plus public procurement aliases) with optional column PII hashing (`TONOPLAST_PII_COLUMNS`). | **Import & Column Mapper**, `POST /api/v1/ingest/{table_name}`, `tonoplast validate`, [`src/tonoplast/ingestion/`](src/tonoplast/ingestion/) |
| **2. Harmonize SKU, UOM & Dates** | Normalizes pack, weight, volume, and length units (`BOX_100`, `PK_50`, `CRATE_40`, `CTN`, `ROLL`, `DRUM`, `DZN`, `GROSS`, `MT ↔ KG ↔ EA`, `GAL/QT ↔ LTR`, `FT/YD ↔ MTR`), resolves vendor SKUs via `SUPPLIER_CATALOG_CROSS_REF` or guarded Jaro-Winkler (`>= 0.85` with revision & transposition checks), and parses mixed date formats. | [`src/tonoplast/engine/harmonizer.py`](src/tonoplast/engine/harmonizer.py), [`src/tonoplast/rules/`](src/tonoplast/rules/) |
| **3. Triage, Approve & Alert** | Flags `UNMATCHED_PO`, `SHORT_AGAINST_PO`, `INVALID_OR_MISSING_ETA`, `SKU_REVIEW_REQUIRED`, `CRITICAL_SHORT_SHIPMENT_EXPOSED`, and `DUPLICATE_PAYLOAD_SUPPRESSED`. Planners approve or roll back fixes into a local SHA-256 hash-chained ledger, with optional Webhook/Slack notifications (`POST /api/v1/alerts/shortages`). | **Dispatch Exception Queue**, `vw_triage_dispatch_queue`, `AUDIT_LOG_LEDGER`, [`plugins.py`](src/tonoplast/engine/plugins.py) |
| **4. True ATP & BOM Risk** | Computes physical **True ATP** (`max(0, Q_wms - Q_allocated - Q_hold)`) to expose phantom stock, then runs `WITH RECURSIVE` multi-level BOM explosions against `PRODUCTION_SCHEDULES` to quantify line coverage hours and stoppage exposure. | **Inventory & BOM Tree**, `vw_inventory_true_atp`, `vw_bom_line_starvation_risk` |
| **5. What-If Simulation** | Models transit delays, QA quarantine spikes, and demand surges with an additive exposure attribution waterfall. | **What-If Disruption Planner**, `SIMULATION_PARAMETERS` |
| **6. 3-Way AP Audit & Export** | Matches `PO ↔ ASN/GRN ↔ Supplier Invoice` to catch `DUPLICATE_INVOICE`, `RATE_ABOVE_PO`, `INVOICE_EXCEEDS_GRN`, and `SHORT_DELIVERY_VARIANCE` before payment release, and exports a currency-neutral 6-sheet `.xlsx` audit pack. | **3-Way AP Cash Defense**, **DuckDB SQL & Audit Ledger**, `GET /api/v1/export/reconciliation`, `tonoplast audit` |

---

## Live Preview: Operational Cockpit & Audit Export

### 1. Dispatch Exception Queue, Column Mapper & 3-Way AP Cash Defense (`http://localhost:8000`)
Surfaces unmatched POs, interactive CSV/XLSX/PDF column auto-mapping, supplier SKU/UOM conversions, short shipments, physical True ATP stock, production shortage exposure, and pre-payment 3-way AP invoice audits:

![Tonoplast Operational Dispatch Exception Queue](assets/screenshots/cockpit-triage.png)

![Tonoplast Interactive Column Mapper](assets/screenshots/cockpit-column-mapper.png)

![Tonoplast 3-Way AP Cash Defense](assets/screenshots/cockpit-ap-audit.png)

### 2. Exported 6-Sheet Excel Reconciliation Pack (`tonoplast_reconciliation_pack.xlsx`)
One-click currency-neutral workbook export (`GET /api/v1/export/reconciliation`) containing `Executive_Summary`, `ASN_Reconciliation`, `True_ATP_&_Phantom_Stock`, `BOM_Starvation_Risks`, `AP_3Way_Reconciliation`, and `SHA256_Audit_Ledger`:

![Tonoplast Exported 6-Sheet Excel Reconciliation Pack](assets/screenshots/reconciliation-workbook.png)

---

## Verified Benchmarks & Offline Pilot Audit

Tonoplast's benchmarks strictly separate independent third-party public datasets, QA scale/privacy checks (`v0.3.7`), and our synthetic plant model (`seed=202610`):

- **Third-Party SAP P2P (`BPI Challenge 2019`, 5,000-item CC BY 4.0 sample):** Reconciled `4,678` 3-way PO items (`32,686` SAP events) in `1.74s`; flagged `57/57` (`100%`) excess/unreceipted invoices with `0` false positives across `4,125` clean matches. See [External Benchmarks (`qa/EXTERNAL_BENCHMARKS.md`)](qa/EXTERNAL_BENCHMARKS.md).
- **Third-Party Public POs (`City of Austin 3ebq-e9iz`):** Loaded, validated, and ingested `324,415` real procurement rows (`169,591` POs, `5,797` vendors) into DuckDB in `3.63s`; `7/7` core PO headers auto-mapped, `98.92%` UOM row coverage (`40` real UOM codes), `0` invalid dates.
- **Third-Party B2B PDFs (`ZUGFeRD/corpus`):** Extracted `79/151` ruled-table PDF invoices (`793` rows, `0` crashes in `15.53s`) via `tonoplast[pdf]`, flagging `72` borderless/stylesheet layouts cleanly without mangling text.
- **QA Scale, Chaos & Privacy (`v0.3.7`):** `1,000,000` rows reconciled in `30.05s` (`1.17s` recursive BOM), `F1 = 1.00` golden SKU chaos matching (`0` fabricated weight estimates), and `0` non-loopback outbound calls ([Release Readiness](qa/RELEASE_READINESS.md)).
- **Reference Plant Model (`seed=202610`):** `30.5%` pre-payment AP leak blocked (`9.79M` of `32.11M`), `207.60M` false stoppage alarms cleared, and `13,855` phantom units isolated ([Case Study](docs/case-studies/3-way-ap-and-shortage-recovery.md)).

> **Book a 15-Minute Offline Audit (Design Partner / Pilot #1 Open):** Want to test one anonymized week of your POs, GRNs, and vendor invoices locally on your own laptop with zero cloud uploads? Open a quick request in [GitHub Discussions](https://github.com/tonoplast-labs/tonoplast/discussions/new?category=q-a&title=15-Min+Offline+Pilot+Audit+Request) or message our [LinkedIn Page](https://www.linkedin.com/company/tonoplast/). You can also scrub vendor names and prices locally before sharing headers using [`scripts/anonymize_export.py`](scripts/anonymize_export.py).

---

## Quickstart

### Option A: Standalone Desktop App (No Python / Docker Needed)

Install and launch the native offline desktop app (includes SHA-256 verified in-app updates; no Windows admin rights required):

- **Windows (x64 1-Click Installer)**: [`tonoplast-desktop-windows-x64-setup.exe`](https://github.com/tonoplast-labs/tonoplast/releases/latest/download/tonoplast-desktop-windows-x64-setup.exe) *(portable: [`.zip`](https://github.com/tonoplast-labs/tonoplast/releases/latest/download/tonoplast-desktop-windows-x64.zip))*
- **macOS (Apple Disk Image)**: [`tonoplast-desktop-macos.dmg`](https://github.com/tonoplast-labs/tonoplast/releases/latest/download/tonoplast-desktop-macos.dmg) *(portable: [`.tar.gz`](https://github.com/tonoplast-labs/tonoplast/releases/latest/download/tonoplast-desktop-macos.tar.gz))*
- **Checksums**: [`SHA256SUMS.txt`](https://github.com/tonoplast-labs/tonoplast/releases/latest/download/SHA256SUMS.txt)

### Option B: Local Python / CLI (Fastest for Contributors & Pilots)

```bash
git clone https://github.com/tonoplast-labs/tonoplast.git
cd tonoplast

python -m venv .venv
source .venv/Scripts/activate   # Windows Git Bash (PowerShell: .\.venv\Scripts\Activate.ps1 | Linux/macOS: source .venv/bin/activate)
pip install -e ".[dev]"

# Launch Cockpit UI (:8000) + REST API (:8000/docs) with built-in deterministic sample plant data
tonoplast serve --demo

# Or boot clean with empty tables to upload your own CSV/XLSX files
tonoplast serve

# Or launch a persistent OS workspace (native window when installed with .[desktop])
tonoplast desktop --demo

# Or run headless CLI schema validation & 6-sheet Excel audit export
tonoplast validate path/to/asn_lines_raw.csv --table ASN_LINES_RAW
tonoplast audit --demo --out tonoplast_reconciliation_pack.xlsx
```

### Option C: Docker Compose

```bash
docker compose up -d

# Or pull the released image from GitHub Container Registry:
# docker pull ghcr.io/tonoplast-labs/tonoplast:latest
```

Starts with a clean empty workspace (`TONOPLAST_DEMO_MODE=false`): download starter templates in **Import & Column Mapper**, upload your `.csv`/`.xlsx` sheets, or click **Load Demo Plant Dataset** in **Dispatch Exception Queue** (or **Workspace → Load Demo Plant Dataset**) to explore prebuilt plant data.

- **Reconciliation Cockpit UI**: `http://localhost:8000`
- **REST API & Swagger Docs**: `http://localhost:8000/docs`

### Option D: Security, Privacy & Alerting Configuration ([`.env.example`](.env.example))

- **Locale & Custom Rule Packs**: Configure `TONOPLAST_CURRENCY_CODE` (`INR`, `USD`, `EUR`, `GBP`), `TONOPLAST_CURRENCY_SYMBOL`, `TONOPLAST_TIMEZONE`, `TONOPLAST_NUMBER_FORMAT` (`auto`, `indian`, `compact`), and `TONOPLAST_RULE_PACKS`.
- **API Auth, Upload Caps & Rate Limiting**: Protect `/api/v1/*` with `TONOPLAST_API_KEY`, cap payloads via `TONOPLAST_MAX_UPLOAD_MB` (`25` MB default), set `TONOPLAST_CORS_ORIGINS`, and throttle per-IP API traffic with `TONOPLAST_RATE_LIMIT_PER_MIN` (`HTTP 429` + `Retry-After`).
- **Ingestion PII Hashing & Offline Anonymizer**: Hash sensitive columns on ingestion via `TONOPLAST_PII_COLUMNS` and `TONOPLAST_PII_SALT`, or scrub sample CSV/XLSX files offline with [`scripts/anonymize_export.py`](scripts/anonymize_export.py).
- **Webhook & Slack Shortage Alerts**: Set `TONOPLAST_WEBHOOK_URL` (JSON) or `TONOPLAST_SLACK_WEBHOOK_URL` (`{"text": ...}`) to receive override events and trigger critical shortage alerts via `POST /api/v1/alerts/shortages`.

---

## Core Architecture & Repository Map

```
  CSV / Excel / PDF ──► Column Auto-Mapper ──► DuckDB Embedded Columnar SQL
  (ASNs, POs, WMS,       (YAML Rule Packs &     ├─ Python UDFs (UOM, Fuzzy SKU, Dates)
   BOMs, Schedules,       Validation Warnings)  ├─ True ATP Inventory View
   Supplier Invoices)                           ├─ Recursive N-Level BOM Explosion
                                                ├─ 3-Way AP Reconciliation View
                                                └─ Queue, Exceptions & Exposure Summary
                                                       │
                             ┌─────────────────────────┴─────────────────────────┐
                             ▼                                                   ▼
                   Cockpit SPA (:8000/)                              FastAPI REST API (:8000/docs)
```

| Path | Purpose |
| :--- | :--- |
| [`src/tonoplast/rules/`](src/tonoplast/rules/) | Git-versioned YAML rule packs for table aliases, ERP/marketplace profiles, UOM synonyms, and reason codes |
| [`src/tonoplast/ingestion/`](src/tonoplast/ingestion/) | CSV, Excel, and optional PDF (`tonoplast[pdf]`) ingestion, rule-pack loader, auto-mapper, PII hashing, and starter templates |
| [`src/tonoplast/engine/`](src/tonoplast/engine/) | DuckDB DDL (`schema.sql`), analytical views (`views.sql`), `harmonizer.py` UDFs, `TonoplastClient`, SHA-256 audit log, `plugins.py` |
| [`src/tonoplast/api/`](src/tonoplast/api/) | FastAPI REST endpoints (`/api/v1/*`, `/health`), API-key/rate-limit middleware, and static SPA host |
| [`frontend/`](frontend/) | React + TypeScript + Tailwind Cockpit SPA (compiled into `src/tonoplast/web_dist/`) |
| [`src/tonoplast/desktop/`](src/tonoplast/desktop/) | Persistent OS plant workspace storage (`workspaces.py`) and `pywebview` desktop launcher |
| [`src/tonoplast/data_generator/`](src/tonoplast/data_generator/) | Deterministic manufacturing & chaos sample dataset generator (`seed=202610`) |
| [`tests/`](tests/) | Automated `pytest` suite covering harmonization, SQL views, BOM explosion, 3-way AP, webhooks/rate limits/PII, external benchmarks, and UI smoke checks |

---

## Contribute — Raise an Issue, Get Assigned Immediately

We don't want contributors stuck waiting for maintainers to publish `good first issue` tickets.

**Our First-Contribution Rule:**
- **Raise a valid issue → get assigned without question.** If you explore Tonoplast, spot a genuine bug, missing ERP/marketplace CSV adapter, UOM/date edge case, UI/UX rough edge, or missing test/doc, open an issue and check **"I would like to work on this issue"**. Once confirmed valid, **you have top priority and will be assigned right away**.
- You can also inspect [open issues](https://github.com/tonoplast-labs/tonoplast/issues) or [ROADMAP.md](ROADMAP.md) to propose and claim Phase 1 / Phase 2 Community improvements.

**Great areas to explore and raise your own issue:**
1. **ERP / Accounting / Marketplace Adapters (`src/tonoplast/rules/*.yml`)**: Add column aliases or UOM synonyms for real-world exports (SAP, TallyPrime, Zoho, QuickBooks, Odoo, NetSuite, Shopify, Amazon FBA, Blinkit/Zepto/Instamart).
2. **Ingestion & Harmonization Edge Cases**: Mixed date formats, decimal/comma locales, weird `.xlsx`/`.pdf` layouts, or SKU matching false positives/negatives.
3. **DuckDB SQL & 3-Way AP Logic (`views.sql`)**: Edge cases in True ATP, multi-level BOM scrap/cycles, or invoice rate/quantity tolerances.
4. **Cockpit UI & Accessibility (`frontend/src/`)**: Keyboard workflows, filter/search UX, clearer empty states, error handling, and mobile layout.
5. **Tests, CLI & Documentation (`tests/`, `cli.py`, `docs/`)**: Missing regression tests, helpful CLI error messages, or clearer onboarding guides.

Read the full **[1st Contribution Guide (`CONTRIBUTING.md`)](CONTRIBUTING.md)** before opening your first issue or PR.

---

## Open Core Edition Matrix

Tonoplast follows an Open Core model pairing this MIT-licensed Community codebase with optional commercial Enterprise plugins and managed Cloud hosting:

| Capability | Tonoplast Community (Free · Open Source) | Tonoplast Enterprise (Paid) | Tonoplast Cloud (Optional Managed SaaS) |
| :--- | :---: | :---: | :---: |
| CSV / Excel / PDF supplier data ingestion | Included | Included | Included |
| YAML rule packs, SKU and UOM normalization | Included | Included | Included |
| PO, ASN, and 3-Way AP reconciliation | Included | Included | Included |
| Inventory (True ATP) and recursive BOM calculations | Included | Included | Included |
| Shortage-risk cockpit dashboard & 6-sheet `.xlsx` export | Included | Included | Included |
| Local Docker / Desktop deployment & REST API + Swagger docs | Included | Included | Included |
| API key auth, IP rate limiting & ingestion PII hashing | Included | Included | Included |
| Webhook & Slack alerts (overrides & critical shortages) | Included | Included | Included |
| SAP / Oracle / other live ERP connectors | — | Included | Included |
| EDI integration (X12 / EDIFACT) | — | Included | Included |
| Multi-plant & multi-tenant management | — | Included | Included |
| Role-based permissions (RBAC) & SSO (SAML / OIDC) | — | Included | Included |
| Multi-step approval workflows & compliance audit exports | — | Included | Included |
| Teams, PagerDuty & multi-step escalation routing | — | Included | Included |
| Managed upgrades & commercial support | — | Included | Included |
| Managed hosting, automated backups & centralized monitoring | — | — | Included |

Extension interfaces for custom connectors, auth providers, and notification sinks live in [`src/tonoplast/engine/plugins.py`](src/tonoplast/engine/plugins.py). See [ROADMAP.md](ROADMAP.md) for upcoming Core Engine, Multi-Pack, Enterprise, and Cloud milestones.

---

## Automated Tests

```bash
python -m pytest -v

# Docs & frontend checks when editing docs/ or frontend/:
mkdocs build --strict
cd frontend && npm run build
```

Covers UOM/SKU/date harmonization, YAML rule packs, DuckDB analytical SQL views, recursive multi-level BOM explosions, 3-way AP invoice audits, SHA-256 audit chain integrity, CSV/Excel/PDF ingestion, FastAPI REST endpoints, webhook/Slack sinks, rate limiting, PII hashing, external dataset regressions ([`tests/test_external_benchmarks.py`](tests/test_external_benchmarks.py)), scale benchmarks, and React Cockpit SPA integration.

---

## Documentation & Problem Guides

- [Full Docs Site](https://tonoplast-labs.github.io/tonoplast/) &nbsp;|&nbsp; [AI Index (`llms.txt`)](docs/llms.txt) &nbsp;|&nbsp; [Full AI Spec (`llms-full.txt`)](docs/llms-full.txt) &nbsp;|&nbsp; [Agent Guide (`AGENTS.md`)](AGENTS.md)
- [Case Study: 3-Way AP & Shortage Recovery](docs/case-studies/3-way-ap-and-shortage-recovery.md) &nbsp;|&nbsp; [Canonical Schemas & Column Aliases](docs/reference/schemas.md) &nbsp;|&nbsp; [REST API Reference](docs/reference/rest-api.md) &nbsp;|&nbsp; [Python SDK & Plugins](docs/reference/python-and-plugins.md) &nbsp;|&nbsp; [Benchmarks](docs/reference/benchmarks.md)
- [Fix Supplier SKU & UOM Drift](docs/guides/sku-uom-harmonization.md)
- [Catch Phantom Inventory with True ATP](docs/guides/true-atp-phantom-stock.md)
- [Multi-Level BOM Starvation in SQL](docs/guides/bom-starvation-sql.md)
- [Reconcile SAP, Tally & Zoho Spreadsheets](docs/guides/spreadsheet-erp-reconciliation.md)
- [FAQ & Comparison](docs/faq-and-comparison.md)

---

## Support the Project

If Tonoplast saves your team reconciliation hours or gives you a great first open-source contribution, consider giving this repository a **Star** on GitHub — it helps other operations engineers and contributors discover the project.

---

## License

Licensed under the [MIT License](LICENSE).
