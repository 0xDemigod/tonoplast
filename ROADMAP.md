# Tonoplast Product & Engineering Roadmap

**Tonoplast** is an open-core deterministic supply chain and commercial reconciliation engine powered by embedded **DuckDB** columnar SQL, Python harmonization UDFs, and a human-in-the-loop cryptographic audit trail.

Our guiding architectural principle is **deterministic-edge reconciliation** (*never invent numbers*): document extraction and column auto-mapping feed strict **Pydantic** schemas and **DuckDB SQL** rule packs, with human approval gates and verifiable exports.

---

## Core Business Problems Solved (Boundary Integrity Map)

In the broadest sense, Tonoplast solves **Enterprise Boundary Integrity**—the operational and financial breakdowns that happen whenever materials, orders, invoices, or money cross between a business and external counterparties (suppliers, warehouses, transporters, marketplaces):

1. **Cross-Enterprise Dialect Mismatch `[Live]`:** Eliminates breakdowns when suppliers, warehouses, transporters, and partners use different SKU names, packaging units, date styles, and document formats for the exact same product.
2. **Pre-Payment Vendor Overbilling `[Live]`:** Stops accounts from paying duplicate bills, rates higher than agreed POs, or invoices for goods that never physically arrived.
3. **Platform & Freight Financial Incursions `[Planned — Track A/B]`:** Catches wrongful short-GRN claims, stacked penalties, buried ad-deductions, and transporter rate-card overcharges before recovery windows expire.
4. **Phantom Stock & False Availability `[Live]`:** Exposes inventory that looks free on paper while actually being damaged, stuck in quality hold, missing on the floor, or reserved for another order.
5. **Cascade Order & Production Starvation `[Live / Cross-Order Pegging Planned]`:** Predicts which missing part, late truck, or defect spike will halt an assembly line or miss a delivery deadline—and clears false shortage alarms.
6. **Blind Buying & Price Creep `[Planned — Track A]`:** Stops overpaying when vendors send messy quotes with incomparable units, hidden freight, and gradual off-contract price increases.
7. **Dead Stock, Expiry & Trapped Working Capital `[Planned]`:** Surfaces idle/slow-moving stock, near-expiry write-off risk, and uncollected damage/scheme/tax claims that freeze cash.
8. **Silent Spreadsheet Manipulation `[Live]`:** Ends untracked manual Excel fixes where no one knows who altered a number or why, giving owners and auditors verifiable proof.
9. **Forced Cloud & Credential Exposure `[Live]`:** Lets businesses audit sensitive vendor prices, margins, and bills locally without uploading trade secrets or handing portal logins to third parties.

> **Unifying thesis:** Tonoplast sits at the edge of an enterprise to stop **silent cash incursions**, **frozen working capital (dead stock / missed claims)**, and **surprise operational halts** caused by mismatched external data.

---

## Released — `v0.3.7` (Current Release)

Built across `v0.1.0` through [`v0.3.7`](https://github.com/tonoplast-labs/tonoplast/releases/tag/v0.3.7), the Community core engine already ships:

- **Unified FastAPI + React Cockpit Workbench (`v0.3.2`–`v0.3.7`)**: Compiled React + TypeScript + Tailwind Cockpit (`frontend/` → `src/tonoplast/web_dist/`) served alongside Swagger/OpenAPI docs on `:8000` with 6 Activity Rail workbenches (`Dispatch Exception Queue`, `3-Way AP Cash Defense`, `Inventory & BOM Tree`, `What-If Disruption Planner`, `Import & Column Mapper`, `DuckDB SQL & Audit Ledger`), DuckDB Schema Explorer (`Ctrl+B`), Command Palette (`Ctrl+K`), and an integrated desktop titlebar.
- **Git-Versioned YAML Rule Packs (`v0.3.3`)**: Externalized table column aliases, UOM synonyms, and reason-code taxonomies into [`src/tonoplast/rules/*.yml`](src/tonoplast/rules/) with `TONOPLAST_RULE_PACKS` layering (`00_core_tables.yml`, `01_sap_mb52_me2n.yml`, `02_tallyprime_zoho.yml`, `03_erp_marketplaces.yml`, `10_uom_synonyms.yml`, `20_reason_codes.yml`), covering SAP, TallyPrime, Zoho, Odoo/ERPNext, NetSuite, Dynamics 365, Shopify, and Amazon FBA headers.
- **Optional PDF Table Ingestion (`v0.3.3` · `pip install "tonoplast[pdf]"`)**: Bounded, local-first PDF table extraction via `pdfplumber` with verbatim cell values and page citations (zero LLM arithmetic).
- **3-Way AP Reconciliation & Case Study (`v0.2.1`)**: `SUPPLIER_INVOICES` ingestion and `vw_ap_three_way_reconciliation` matching `PO ↔ ASN/GRN ↔ Supplier Invoice` to flag `DUPLICATE_INVOICE`, `RATE_ABOVE_PO`, `INVOICE_EXCEEDS_GRN`, and `SHORT_DELIVERY_VARIANCE`, plus the reproducible [3-Way AP & Shortage Recovery Case Study](docs/case-studies/3-way-ap-and-shortage-recovery.md).
- **6-Sheet Excel Reconciliation Pack (`v0.2.1`+)**: One-click `GET /api/v1/export/reconciliation` and `tonoplast audit` workbook export (`Executive_Summary`, `ASN_Reconciliation`, `True_ATP_&_Phantom_Stock`, `BOM_Starvation_Risks`, `AP_3Way_Reconciliation`, `SHA256_Audit_Ledger`).
- **Native Desktop Workspace App & CLI (`v0.3.0`)**: `tonoplast serve`, `tonoplast desktop` (`pywebview` + persistent OS plant workspaces), `tonoplast validate`, and `tonoplast audit`.
- **Clean Pilot Startup, Multi-Currency & Guardrails (`v0.2.0`)**: Shared DuckDB client (`TONOPLAST_DEMO_MODE=false` empty startup), interactive column mapper (`#7`, `#8`), configurable `WorkspaceConfig` (`TONOPLAST_CURRENCY_CODE`, `TONOPLAST_NUMBER_FORMAT`), `TONOPLAST_API_KEY`, upload caps (`TONOPLAST_MAX_UPLOAD_MB`), `tonoplast.plugins` entry points, and non-root Docker execution.

---

## Phase 1 (Next Core Milestones) — `v0.3.x` *(Open for Contributors)*

Remaining Community core foundations where contributors can raise and own issues:

- **Ingestion PII-Scrubbing & API Rate Limiting**: Add optional ingestion PII-masking/hashing hooks and configurable API rate limiting for multi-user pilot deployments.
- **Extended Document Layout Extraction**: Optional complex/scanned PDF table support (e.g., Docling integration) layered cleanly onto `tonoplast[pdf]` with strict Pydantic schema output and source/page citations.
- **Discrepancy PDF & Evidence ZIP Bundles**: Printable per-vendor discrepancy PDFs and evidence ZIP packs complementing the 6-sheet `.xlsx` export.
- **More Community YAML Rule Packs**: Community-contributed column-alias and UOM packs for additional ERPs, accounting exports, and regional marketplaces in [`src/tonoplast/rules/`](src/tonoplast/rules/).

---

## Phase 2 — Vertical Expansion Packs (`v0.4.0`)

Built on top of the Phase 1 Core Engine, Tonoplast expands into deeper **verifiable cash defense and trapped-cash recovery** packs without requiring upfront ERP credentials:

### Track A — Manufacturing Supply Chain & Procurement Cash Defense
Extends Tonoplast's existing 3-Way AP foundation (`vw_ap_three_way_reconciliation`) into full procurement and finance defense:

- **Multi-Vendor Dirty Quote / RFQ Normalizer**: Normalize messy supplier quotes (PDFs, Excel sheets, tabular exports) with conflicting UOMs, freight, and tax lines into side-by-side landed-cost comparison matrices.
- **Accounting & Freight Exports**: Export balanced **TallyPrime XML** vouchers / Debit-Credit Notes and Zoho Books CSVs, plus transporter freight rate-card audit checks.

### Track B — Quick-Commerce & Marketplace Deduction Reconciliation Pack
Adapts Tonoplast's core SKU/UOM normalization, fuzzy alias matching, and DuckDB reconciliation engine into a dedicated **Quick-Commerce 4-Way Reconciliation Pack** (`Blinkit`, `Zepto`, `Swiggy Instamart`, expanding to Modern Trade & 1P Marketplaces):

- **Channel Parsers & 4-Way Matching (`PO ↔ Dispatched Invoice ↔ GRN ↔ Payout / Debit Note`)**: Reconcile seller-exported POs, invoices, dark-store GRNs, debit notes, and payout sheets with zero portal-credential dependency.
- **Deterministic Deduction Taxonomy**: Classify discrepancies into actionable reason codes (`SHORT_NOT_IN_GRN`, `RATE_BELOW_PO`, `PENALTY_STACKED`, `AD_NETTED_IN_COMM`, `EXPIRY_DISPUTE`, `UNEXPLAINED_SHORT`) while separating ad-spend tax invoices from product deductions.
- **Dispute Window & Recovery Lifecycle Tracking**: Track claims across `Identified → Submitted → Approved → Bank Credited` with dispute-deadline countdown alerts (e.g., 30-day platform claim windows).
- **48-Hour Audit Workflow (`tonoplast audit`)**: Output channel-formatted dispute ZIP packs, discrepancy ledgers, and accounting credit-note exports.

---

## Phase 3 — Commercial Tiers (`v0.5.0+` · Separate Private Repositories)

Tonoplast follows a clean Open Core split—external commercial packages extend Community via `tonoplast.plugins` entry points without forking the core engine:

### Tonoplast Enterprise *(Private Commercial Repo)*
- **ERP & Accounting Connectors**: Automated connectors for SAP, Oracle, NetSuite, and local accounting sync agents.
- **EDI Integration**: Native X12 (`850`, `856`, `810`) and EDIFACT ingestion and validation.
- **Multi-Plant & Multi-Tenant Management**: PostgreSQL storage backend with Row-Level Security (RLS) isolating plants and organizations.
- **Enterprise Security & Governance**: SSO (`SAML` / `OIDC`), fine-grained RBAC, multi-step durable approval workflows, and compliance audit exports.
- **Alerting & Escalation**: Real-time Slack, Microsoft Teams, PagerDuty, and email/webhook escalation sinks.

### Tonoplast Cloud *(Private Infra Repo — Optional Managed SaaS)*
- **Managed Multi-Tenant Hosting**: Isolated tenant workspaces, encrypted object storage for audit bundles, and managed PostgreSQL.
- **Operational Reliability**: Automated backups, retention/auto-purge policies, centralized Prometheus/OpenTelemetry observability, and zero-downtime managed upgrades.

---

## How to Get Involved

- Read the **[1st Contribution Guide](CONTRIBUTING.md)** — contributors who open a **valid issue** receive **priority assignment without question**.
- Explore the architecture in [README.md](README.md) and setup instructions in [docs/run-guide.md](docs/run-guide.md).
- Share ideas or ask questions in [GitHub Discussions](https://github.com/tonoplast-labs/tonoplast/discussions), or propose Phase 1 / Phase 2 improvements via [GitHub Issues](https://github.com/tonoplast-labs/tonoplast/issues).
