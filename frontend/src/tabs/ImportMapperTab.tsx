import { useEffect, useMemo, useState } from 'react';
import { AlertTriangle, CheckCircle2, Download, FileSpreadsheet, Sparkles, Upload } from 'lucide-react';
import { api, type PreviewIngestResponse, type TableSchemaMeta } from '../lib/api';
import { CANONICAL_TABLE_META, getTableLabel } from '../lib/tableMeta';

const UNMAPPED = '__UNMAPPED__';
const DOC_FILE_ACCEPT = '.csv,.xlsx,.xlsm,.pdf,.png,.jpg,.jpeg,.webp,.tiff,.tif,.bmp,.xml';
const HEADER_FIELD_DEFS: Array<{ key: string; label: string; placeholder: string }> = [
  { key: 'invoice_number', label: 'Invoice #', placeholder: 'e.g. INV-2026-001' },
  { key: 'po_number_ref', label: 'PO Ref', placeholder: 'Blank -> UNMATCHED_PO' },
  { key: 'invoice_date', label: 'Document Date', placeholder: 'YYYY-MM-DD' },
  { key: 'supplier_id', label: 'Supplier', placeholder: 'Vendor name / ID' },
];
type ExtractionMode = 'auto' | 'layout' | 'xml' | 'ocr';

interface ImportMapperTabProps {
  onRefresh: () => Promise<void>;
  initialTable?: string;
  initialTableRevision: number;
  tableRowCounts?: Record<string, number>;
}

export function ImportMapperTab({ onRefresh, initialTable, initialTableRevision, tableRowCounts }: ImportMapperTabProps) {
  const [tables, setTables] = useState<TableSchemaMeta[]>([]);
  const [selectedTable, setSelectedTable] = useState(initialTable || 'PURCHASE_ORDER_LINES');
  const [autoDetect, setAutoDetect] = useState(!initialTable);
  const [file, setFile] = useState<File | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [requiredOnly, setRequiredOnly] = useState(false);
  const [selectedSheet, setSelectedSheet] = useState<string>('');
  const [extractionMode, setExtractionMode] = useState<ExtractionMode>('auto');
  const [selectedTableIndex, setSelectedTableIndex] = useState<number | null>(null);
  const [headerOverrides, setHeaderOverrides] = useState<Record<string, string>>({});
  const [bucketMode, setBucketMode] = useState<'gross_physical' | 'unrestricted_only'>('gross_physical');
  const [dateFormat, setDateFormat] = useState<'DD/MM/YYYY' | 'MM/DD/YYYY'>('DD/MM/YYYY');
  const [preview, setPreview] = useState<PreviewIngestResponse | null>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [profileJson, setProfileJson] = useState('');
  const [profileName, setProfileName] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  useEffect(() => {
    api
      .getSchemas()
      .then((res) => {
        setTables(res.tables);
        if (!initialTable && res.tables.length && !res.tables.some((t) => t.table_name === selectedTable)) {
          setSelectedTable(res.tables[0].table_name);
        }
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (initialTable && initialTable !== selectedTable) {
      setSelectedTable(initialTable);
      setAutoDetect(false);
      setSelectedSheet('');
      if (file) void runPreview(file, initialTable, { auto: false });
    }
  }, [initialTable, initialTableRevision]);

  const runPreview = async (
    targetFile: File,
    table: string,
    opts?: {
      sheet?: string;
      mappingJson?: string;
      bucket?: string;
      dateFmt?: string;
      auto?: boolean;
      mode?: ExtractionMode;
      tableIdx?: number | null;
      hdrOverrides?: Record<string, string>;
    },
  ) => {
    setBusy(true);
    setNotice(null);
    const useAuto = opts?.auto !== undefined ? opts.auto : autoDetect;
    const activeMode = opts?.mode ?? extractionMode;
    const activeIdx = opts?.tableIdx !== undefined ? opts.tableIdx : selectedTableIndex;
    const activeOverrides = opts?.hdrOverrides !== undefined ? opts.hdrOverrides : headerOverrides;
    try {
      const fd = new FormData();
      fd.append('file', targetFile);
      if (opts?.sheet) fd.append('sheet_name', opts.sheet);
      if (opts?.mappingJson) fd.append('explicit_mapping', opts.mappingJson);
      fd.append('stock_bucket_mode', opts?.bucket || bucketMode);
      fd.append('date_format', opts?.dateFmt || dateFormat);
      fd.append('extraction_mode', activeMode);
      if (activeIdx !== null && activeIdx !== undefined) {
        fd.append('table_index', String(activeIdx));
      }
      if (Object.keys(activeOverrides).length > 0) {
        fd.append('header_overrides', JSON.stringify(activeOverrides));
      }

      const res = useAuto ? await api.autoPreviewIngest(fd) : await api.previewIngest(table, fd);
      setPreview(res);
      if (res.table_name && res.table_name !== selectedTable) {
        setSelectedTable(res.table_name);
      }
      if (res.selected_sheet) setSelectedSheet(res.selected_sheet);
      if (res.selected_table_index !== undefined && res.selected_table_index !== null) {
        setSelectedTableIndex(res.selected_table_index);
      }
      if (opts?.mappingJson) {
        if (res.stock_bucket_mode === 'gross_physical' || res.stock_bucket_mode === 'unrestricted_only') {
          setBucketMode(res.stock_bucket_mode);
        }
        if (res.date_format === 'DD/MM/YYYY' || res.date_format === 'MM/DD/YYYY') {
          setDateFormat(res.date_format);
        }
      }

      const allCanon = new Set([...res.required_columns, ...res.optional_columns]);
      const canonToSrc: Record<string, string> = {};
      for (const [k, v] of Object.entries(res.suggested_mapping)) {
        if (!v) continue;
        if (allCanon.has(k) && !(k in canonToSrc)) {
          canonToSrc[k] = v;
        } else if (allCanon.has(v) && !(v in canonToSrc)) {
          canonToSrc[v] = k;
        }
      }
      setMapping(canonToSrc);
    } catch (err) {
      setPreview(null);
      setNotice({ kind: 'err', text: err instanceof Error ? err.message : 'Preview failed' });
    } finally {
      setBusy(false);
    }
  };

  const duplicateErrors = useMemo(() => {
    const used: Record<string, string[]> = {};
    for (const [canon, src] of Object.entries(mapping)) {
      if (!src || src === UNMAPPED) continue;
      used[src] = used[src] || [];
      used[src].push(canon);
    }
    return Object.entries(used)
      .filter(([, targets]) => targets.length > 1)
      .map(([src, targets]) => `Source column '${src}' is mapped multiple times (${targets.join(', ')}).`);
  }, [mapping]);

  const getPromotedHint = (canon: string): string | null => {
    if (!preview) return null;
    const keyMapByTable: Record<string, Record<string, string>> = {
      SUPPLIER_INVOICES: {
        invoice_number: 'invoice_number',
        invoice_date: 'invoice_date',
        po_number_ref: 'po_number_ref',
        grn_number_ref: 'asn_number',
        supplier_id: 'supplier_id',
      },
      ASN_LINES_RAW: {
        asn_number: 'asn_number',
        po_number_ref: 'po_number_ref',
        supplier_id: 'supplier_id',
        raw_shipment_date: 'invoice_date',
      },
      PURCHASE_ORDER_LINES: {
        po_number: 'po_number_ref',
        supplier_id: 'supplier_id',
        order_date: 'invoice_date',
      },
    };
    const headerKey = keyMapByTable[selectedTable]?.[canon];
    if (headerKey) {
      const ov = headerOverrides[headerKey];
      const extracted = preview.header_fields?.[headerKey];
      const effectiveVal = ov !== undefined ? ov : extracted?.value;
      if (effectiveVal && effectiveVal.trim()) {
        const pgLabel = extracted ? `p.${extracted.page}` : 'header override';
        return `${effectiveVal.trim()} (${pgLabel})`;
      }
    }
    const isDocMedia = Boolean(preview.media_kind && preview.media_kind !== 'tabular');
    if (selectedTable === 'SUPPLIER_INVOICES' && isDocMedia && !preview.missing_required.includes(canon)) {
      if (canon === 'po_number_ref') return 'Blank -> UNMATCHED_PO (no PO on bill)';
      if (canon === 'raw_supplier_sku') return 'Promoted from description column';
      if (canon === 'billed_unit_price') return 'Derived from line amount / qty';
    }
    return null;
  };

  const missingRequired = useMemo(() => {
    if (!preview) return [];
    return preview.required_columns.filter((req) => {
      if (mapping[req] && mapping[req] !== UNMAPPED) return false;
      return getPromotedHint(req) === null;
    });
  }, [preview, mapping, selectedTable, headerOverrides]);

  const buildExplicitMappingJson = () => {
    if (!preview) return '{}';
    const srcToCanon: Record<string, string> = {};
    for (const [canon, src] of Object.entries(mapping)) {
      if (src && src !== UNMAPPED) {
        srcToCanon[src] = canon;
      }
    }
    for (const raw of preview.raw_columns) {
      if (!(raw in srcToCanon)) {
        srcToCanon[raw] = '';
      }
    }
    return JSON.stringify({
      version: 1,
      table_name: selectedTable,
      stock_bucket_mode: bucketMode,
      date_format: dateFormat,
      explicit_mapping: srcToCanon,
    });
  };

  const handleCommit = async () => {
    if (!file || !preview || duplicateErrors.length || missingRequired.length) return;
    setBusy(true);
    setNotice(null);
    try {
      const fd = new FormData();
      fd.append('file', file);
      if (selectedSheet) fd.append('sheet_name', selectedSheet);
      fd.append('explicit_mapping', buildExplicitMappingJson());
      fd.append('stock_bucket_mode', bucketMode);
      fd.append('date_format', dateFormat);
      fd.append('extraction_mode', extractionMode);
      if (selectedTableIndex !== null) {
        fd.append('table_index', String(selectedTableIndex));
      }
      if (Object.keys(headerOverrides).length > 0) {
        fd.append('header_overrides', JSON.stringify(headerOverrides));
      }
      const res = await api.commitIngest(selectedTable, fd);
      await onRefresh();
      setNotice({
        kind: 'ok',
        text: `Ingested ${res.rows_loaded.toLocaleString()} row(s) into ${res.table_name}.${
          res.warnings.length ? ` Warnings: ${res.warnings.join(' | ')}` : ''
        }`,
      });
    } catch (err) {
      setNotice({ kind: 'err', text: err instanceof Error ? err.message : 'Ingest failed' });
    } finally {
      setBusy(false);
    }
  };

  const downloadProfile = () => {
    const content = buildExplicitMappingJson();
    const blob = new Blob([JSON.stringify(JSON.parse(content), null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `tonoplast_mapping_${selectedTable.toLowerCase()}.json`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  const activeMeta = tables.find((t) => t.table_name === selectedTable);

  const groupedTables = useMemo(() => {
    const core = tables
      .filter((t) => CANONICAL_TABLE_META[t.table_name]?.tier === 'core')
      .sort(
        (a, b) =>
          (CANONICAL_TABLE_META[a.table_name]?.step ?? 99) -
          (CANONICAL_TABLE_META[b.table_name]?.step ?? 99),
      );
    const supporting = tables.filter((t) => CANONICAL_TABLE_META[t.table_name]?.tier !== 'core');
    return [
      { title: 'Core Pipeline (Start Here)', list: core },
      { title: 'BOM & Reference Tables', list: supporting },
    ].filter((g) => g.list.length > 0);
  }, [tables]);

  return (
    <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
      {/* Top Toolbar */}
      <div className="h-10 shrink-0 border-b border-border bg-surface-muted px-3 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-xs font-bold text-ink">ETL Import &amp; Column Mapper</span>
          <span className="text-[11px] text-moss hidden sm:inline">&rarr;</span>
          <span className="text-xs font-semibold text-forest truncate">{getTableLabel(selectedTable)}</span>
          <span className="font-mono text-[10.5px] text-moss hidden md:inline">({selectedTable})</span>
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          <a
            href={`/api/v1/templates/${encodeURIComponent(selectedTable)}?format=csv`}
            download={`${selectedTable.toLowerCase()}_template.csv`}
            className="h-7 px-2.5 rounded-sm border border-border bg-surface hover:border-forest text-[11px] font-semibold text-ink inline-flex items-center gap-1"
          >
            <Download className="h-3 w-3" />
            CSV Template
          </a>
          <a
            href="/api/v1/templates"
            download="tonoplast_starter_templates.xlsx"
            className="h-7 px-2.5 rounded-sm border border-border bg-surface hover:border-forest text-[11px] font-semibold text-ink inline-flex items-center gap-1"
          >
            <FileSpreadsheet className="h-3 w-3" />
            All Templates (.xlsx)
          </a>
        </div>
      </div>

      {/* Main Split Workbench */}
      <div className="flex-1 min-h-0 flex flex-col md:flex-row overflow-hidden">
        {/* Left Target Schema List */}
        <aside className="w-full md:w-64 shrink-0 border-b md:border-b-0 md:border-r border-border bg-ivory flex flex-col overflow-hidden">
          <div className="px-3 py-1.5 border-b border-border-light bg-surface text-[10.5px] font-bold uppercase tracking-wider text-moss">
            Target DuckDB Table
          </div>
          <div className="flex-1 overflow-y-auto wb-scroll divide-y divide-border-light">
            {groupedTables.map((grp) => (
              <div key={grp.title}>
                <div className="px-3 py-1 bg-surface-muted/70 text-[9.5px] font-bold uppercase tracking-wider text-moss">
                  {grp.title}
                </div>
                <div className="divide-y divide-border-light">
                  {grp.list.map((t) => {
                    const active = t.table_name === selectedTable;
                    const rowCnt = tableRowCounts?.[t.table_name] ?? 0;
                    const meta = CANONICAL_TABLE_META[t.table_name];
                    return (
                      <button
                        key={t.table_name}
                        type="button"
                        onClick={() => {
                          setSelectedTable(t.table_name);
                          setAutoDetect(false);
                          setSelectedSheet('');
                          setProfileJson('');
                          setProfileName('');
                          if (file) void runPreview(file, t.table_name, { auto: false });
                        }}
                        className={`w-full px-3 py-2 text-left transition-colors ${
                          active ? 'bg-sage-soft border-l-2 border-l-forest' : 'hover:bg-surface'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-[11.5px] font-semibold text-ink truncate">
                            {meta?.step ? `${meta.step}. ` : ''}
                            {meta?.label || t.table_name}
                          </span>
                          <span
                            className={`font-mono text-[10px] tabular-nums shrink-0 ${
                              rowCnt > 0 ? 'text-forest font-semibold' : 'text-moss'
                            }`}
                          >
                            {rowCnt.toLocaleString()}
                          </span>
                        </div>
                        <div className="font-mono text-[10px] text-moss truncate">{t.table_name}</div>
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
        </aside>

        {/* Right File Options + Mapping Grid */}
        <div className="flex-1 min-w-0 flex flex-col overflow-hidden bg-surface">
          {/* Ingestion Config Strip */}
          <div className="shrink-0 border-b border-border bg-ivory p-3 space-y-2.5">
            {activeMeta && (
              <div className="text-[11px] text-moss">
                <strong className="text-ink font-mono">{activeMeta.table_name}</strong>: {activeMeta.description}
              </div>
            )}

            <div className="grid grid-cols-1 lg:grid-cols-3 gap-2.5 items-end">
              <div className="block space-y-1 text-[11px]">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-moss uppercase">
                    Source File (CSV / XLSX / PDF / Image / XML)
                  </span>
                  <button
                    type="button"
                    onClick={() => {
                      const nextAuto = !autoDetect;
                      setAutoDetect(nextAuto);
                      if (file) void runPreview(file, selectedTable, { auto: nextAuto });
                    }}
                    className={`px-1.5 py-0.5 rounded-xs border text-[10px] font-semibold inline-flex items-center gap-1 ${
                      autoDetect
                        ? 'border-forest bg-sage-soft text-canopy'
                        : 'border-border bg-surface text-moss hover:text-ink'
                    }`}
                    title="Auto-classify uploaded documents (invoices, POs, ASNs) using /api/v1/ingest/auto/preview"
                  >
                    <Sparkles className="h-2.5 w-2.5" />
                    {autoDetect ? 'Auto-Detect: ON' : 'Auto-Detect: OFF'}
                  </button>
                </div>
                <input
                  type="file"
                  accept={DOC_FILE_ACCEPT}
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    e.target.value = '';
                    if (!f) return;
                    setFile(f);
                    setSelectedSheet('');
                    setSelectedTableIndex(null);
                    setHeaderOverrides({});
                    void runPreview(f, selectedTable, {
                      mappingJson: profileJson || undefined,
                      tableIdx: null,
                      hdrOverrides: {},
                    });
                  }}
                  className="block w-full text-[11px] text-ink file:mr-2 file:rounded-sm file:border-0 file:bg-forest file:px-3 file:py-1 file:text-[11px] file:font-semibold file:text-white hover:file:bg-canopy cursor-pointer"
                />
              </div>

              <label className="block space-y-1 text-[11px]">
                <span className="font-semibold text-moss uppercase">Regional Date Format</span>
                <select
                  value={dateFormat}
                  onChange={(e) => {
                    const nextFmt = e.target.value as 'DD/MM/YYYY' | 'MM/DD/YYYY';
                    setDateFormat(nextFmt);
                    if (file) {
                      void runPreview(file, selectedTable, {
                        sheet: selectedSheet || undefined,
                        mappingJson: profileJson || undefined,
                        dateFmt: nextFmt,
                      });
                    }
                  }}
                  className="w-full h-7 rounded-sm border border-border bg-surface px-2 text-xs text-ink"
                >
                  <option value="DD/MM/YYYY">DD/MM/YYYY (India / EU / ISO)</option>
                  <option value="MM/DD/YYYY">MM/DD/YYYY (US Standard)</option>
                </select>
              </label>

              {selectedTable === 'WAREHOUSE_INVENTORY_LEDGER' ? (
                <label className="block space-y-1 text-[11px]">
                  <span className="font-semibold text-moss uppercase">Stock Bucket Mode</span>
                  <select
                    value={bucketMode}
                    onChange={(e) => {
                      const nextMode = e.target.value as 'gross_physical' | 'unrestricted_only';
                      setBucketMode(nextMode);
                      if (file) {
                        void runPreview(file, selectedTable, {
                          sheet: selectedSheet || undefined,
                          mappingJson: profileJson || undefined,
                          bucket: nextMode,
                        });
                      }
                    }}
                    className="w-full h-7 rounded-sm border border-border bg-surface px-2 text-xs text-ink"
                  >
                    <option value="gross_physical">Gross Physical Count (Deduct QA Hold from Counted)</option>
                    <option value="unrestricted_only">Unrestricted Stock Only (QA Hold Already Excluded, e.g. SAP MB52)</option>
                  </select>
                </label>
              ) : (
                <div className="block space-y-1 text-[11px]">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-moss uppercase">
                      Load Saved Mapping Profile (.json)
                    </span>
                    {profileJson && (
                      <button
                        type="button"
                        onClick={() => {
                          setProfileJson('');
                          setProfileName('');
                          if (file) void runPreview(file, selectedTable, { sheet: selectedSheet || undefined });
                        }}
                        className="text-[10.5px] font-semibold text-danger hover:underline"
                      >
                        Clear{profileName ? ` (${profileName})` : ''}
                      </button>
                    )}
                  </div>
                  <input
                    type="file"
                    accept=".json"
                    onChange={async (e) => {
                      const jf = e.target.files?.[0];
                      e.target.value = '';
                      if (!jf) return;
                      const txt = await jf.text();
                      setProfileJson(txt);
                      setProfileName(jf.name);
                      if (file) void runPreview(file, selectedTable, { sheet: selectedSheet, mappingJson: txt });
                    }}
                    className="block w-full text-[11px] text-moss file:mr-2 file:rounded-sm file:border file:border-border file:bg-surface file:px-2 file:py-0.5 file:text-[11px] file:font-semibold file:text-ink"
                  />
                </div>
              )}
            </div>

            {preview && preview.sheet_names.length > 1 && (
              <label className="inline-flex items-center gap-2 text-xs">
                <span className="font-semibold text-moss">Excel Sheet:</span>
                <select
                  value={selectedSheet}
                  onChange={(e) => {
                    const s = e.target.value;
                    setSelectedSheet(s);
                    if (file) void runPreview(file, selectedTable, { sheet: s, mappingJson: profileJson || undefined });
                  }}
                  className="h-7 rounded-sm border border-border bg-surface px-2 text-xs text-ink"
                >
                  {preview.sheet_names.map((name) => (
                    <option key={name} value={name}>
                      {name}
                    </option>
                  ))}
                </select>
              </label>
            )}

            {notice && (
              <div
                className={`rounded-sm border px-3 py-1.5 text-xs font-medium ${
                  notice.kind === 'ok'
                    ? 'border-forest/30 bg-sage-soft text-canopy'
                    : 'border-danger/30 bg-danger-soft text-danger'
                }`}
              >
                {notice.text}
              </div>
            )}
          </div>

          {/* Interactive Column Mapper Table + Drag & Drop Zone */}
          {!preview ? (
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragOver(true);
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragOver(false);
                const dropped = e.dataTransfer.files?.[0];
                if (!dropped) return;
                setFile(dropped);
                setSelectedSheet('');
                setSelectedTableIndex(null);
                setHeaderOverrides({});
                void runPreview(dropped, selectedTable, {
                  mappingJson: profileJson || undefined,
                  tableIdx: null,
                  hdrOverrides: {},
                });
              }}
              className="flex-1 flex flex-col items-center justify-center p-8 text-center text-xs text-moss"
            >
              <label
                className={`max-w-md w-full border-2 border-dashed rounded-sm p-8 flex flex-col items-center gap-2.5 cursor-pointer transition-colors ${
                  dragOver ? 'border-forest bg-sage-soft/50 text-ink' : 'border-border bg-ivory/60 hover:border-forest/70'
                }`}
              >
                <Upload className="h-7 w-7 text-forest" />
                <div className="text-xs font-semibold text-ink">
                  Drop CSV, Excel, PDF, XML, or quote photo here
                </div>
                <div className="text-[11px] text-moss">
                  {autoDetect ? (
                    <>
                      or click to browse — Tonoplast will auto-classify &amp; map (fallback:{' '}
                      <strong className="font-mono text-ink">{selectedTable}</strong>)
                    </>
                  ) : (
                    <>
                      or click to browse and auto-map into{' '}
                      <strong className="font-mono text-ink">{selectedTable}</strong>
                    </>
                  )}
                </div>
                <input
                  type="file"
                  accept={DOC_FILE_ACCEPT}
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    e.target.value = '';
                    if (!f) return;
                    setFile(f);
                    setSelectedSheet('');
                    setSelectedTableIndex(null);
                    setHeaderOverrides({});
                    void runPreview(f, selectedTable, {
                      mappingJson: profileJson || undefined,
                      tableIdx: null,
                      hdrOverrides: {},
                    });
                  }}
                />
              </label>
            </div>
          ) : (
            <div className="flex-1 min-h-0 flex flex-col overflow-hidden">
              <div className="h-9 shrink-0 border-b border-border bg-surface-muted px-3 flex items-center justify-between gap-2">
                <div className="text-xs font-semibold text-ink truncate">
                  {preview.filename} &bull; {preview.row_count.toLocaleString()} row(s) detected
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setRequiredOnly((v) => !v)}
                    className={`h-7 px-2.5 rounded-sm border text-[11px] font-semibold ${
                      requiredOnly
                        ? 'border-forest bg-sage-soft text-canopy'
                        : 'border-border bg-surface text-moss hover:text-ink'
                    }`}
                  >
                    {requiredOnly ? 'Required Only' : 'All Fields'}
                  </button>
                  <button
                    type="button"
                    onClick={downloadProfile}
                    className="h-7 px-2.5 rounded-sm border border-border bg-surface text-[11px] font-semibold text-ink hover:border-forest"
                  >
                    Save Profile (.json)
                  </button>
                  <button
                    type="button"
                    disabled={busy || duplicateErrors.length > 0 || missingRequired.length > 0}
                    onClick={handleCommit}
                    className="h-7 px-3 rounded-sm bg-forest hover:bg-canopy text-white text-[11px] font-semibold inline-flex items-center gap-1 disabled:opacity-45"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    {busy ? 'Importing...' : `Commit ${preview.row_count.toLocaleString()} Rows`}
                  </button>
                </div>
              </div>

              {preview.media_kind && preview.media_kind !== 'tabular' && (
                <div className="shrink-0 border-b border-border bg-ivory/80 px-3 py-2 space-y-2 text-[11px]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-bold uppercase tracking-wider text-moss">Document Intake</span>
                      <span className="rounded-xs border border-border bg-surface px-1.5 py-0.5 font-mono text-[10px] text-ink">
                        {preview.media_kind}
                      </span>
                      {preview.extraction_method && (
                        <span className="rounded-xs border border-border bg-surface px-1.5 py-0.5 font-mono text-[10px] text-moss">
                          {preview.extraction_method}
                        </span>
                      )}
                      {typeof preview.overall_confidence === 'number' && (
                        <span
                          className={`rounded-xs border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                            preview.overall_confidence >= 0.85
                              ? 'border-forest/30 bg-sage-soft text-canopy'
                              : preview.overall_confidence >= 0.65
                                ? 'border-warning/40 bg-warning-soft text-warning'
                                : 'border-danger/30 bg-danger-soft text-danger'
                          }`}
                        >
                          Conf {Math.round(preview.overall_confidence * 100)}%
                        </span>
                      )}
                      {preview.suggested_table && (
                        <span className="rounded-xs border border-forest/30 bg-sage-soft px-1.5 py-0.5 text-[10px] font-semibold text-canopy">
                          Detected: {preview.suggested_table}
                        </span>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      <label className="inline-flex items-center gap-1">
                        <span className="text-[10px] font-semibold uppercase text-moss">Extractor</span>
                        <select
                          aria-label="Extraction Mode"
                          value={extractionMode}
                          onChange={(e) => {
                            const nextMode = e.target.value as ExtractionMode;
                            setExtractionMode(nextMode);
                            setSelectedTableIndex(null);
                            if (file) {
                              void runPreview(file, selectedTable, {
                                mode: nextMode,
                                tableIdx: null,
                                mappingJson: profileJson || undefined,
                              });
                            }
                          }}
                          className="h-6 rounded-sm border border-border bg-surface px-1.5 text-[11px] text-ink"
                        >
                          <option value="auto">Auto (Hybrid XML + Layout + OCR)</option>
                          <option value="layout">Visual PDF Layout</option>
                          <option value="xml">Embedded E-Invoice XML</option>
                          <option value="ocr">Local OCR (Scan / Photo)</option>
                        </select>
                      </label>

                      {preview.candidate_tables && preview.candidate_tables.length > 1 && (
                        <label className="inline-flex items-center gap-1">
                          <span className="text-[10px] font-semibold uppercase text-moss">Table</span>
                          <select
                            aria-label="Candidate Table"
                            value={String(selectedTableIndex ?? preview.selected_table_index ?? 0)}
                            onChange={(e) => {
                              const idx = Number(e.target.value);
                              setSelectedTableIndex(idx);
                              if (file) {
                                void runPreview(file, selectedTable, {
                                  tableIdx: idx,
                                  mappingJson: profileJson || undefined,
                                });
                              }
                            }}
                            className="h-6 rounded-sm border border-border bg-surface px-1.5 text-[11px] text-ink"
                          >
                            {preview.candidate_tables.map((cand) => (
                              <option key={cand.table_index} value={String(cand.table_index)}>
                                #{cand.table_index + 1} (p.{cand.pages.join(',') || '1'} &bull; {cand.row_count} rows &bull;{' '}
                                {cand.extraction_method})
                              </option>
                            ))}
                          </select>
                        </label>
                      )}
                    </div>
                  </div>

                  {(preview.xml_visual_discrepancies?.length ||
                    preview.warnings?.some((w) =>
                      /LOW_OCR_CONFIDENCE|SUMMARY_ONLY|NO_PO_REFERENCE|Failed parsing/i.test(w),
                    )) && (
                    <div className="rounded-xs border border-warning/40 bg-warning-soft px-2.5 py-1.5 text-[11px] text-warning flex items-start gap-1.5">
                      <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
                      <div className="space-y-0.5">
                        {(preview.xml_visual_discrepancies ?? []).map((msg) => (
                          <div key={msg}>{msg}</div>
                        ))}
                        {(preview.warnings ?? [])
                          .filter((w) => /LOW_OCR_CONFIDENCE|SUMMARY_ONLY|NO_PO_REFERENCE/i.test(w))
                          .map((msg) => (
                            <div key={msg}>{msg}</div>
                          ))}
                      </div>
                    </div>
                  )}

                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2 pt-0.5">
                    {HEADER_FIELD_DEFS.map(({ key, label, placeholder }) => {
                      const extracted = preview.header_fields?.[key];
                      const currentVal = headerOverrides[key] ?? extracted?.value ?? '';
                      const isOverridden = key in headerOverrides;
                      return (
                        <label key={key} className="block space-y-0.5">
                          <div className="flex items-center justify-between gap-1 text-[10px]">
                            <span className="font-semibold text-moss uppercase">{label}</span>
                            {isOverridden ? (
                              <span className="font-mono text-forest font-semibold">edited</span>
                            ) : extracted ? (
                              <span
                                className="font-mono text-moss"
                                title={`${extracted.source_label}: ${extracted.raw_snippet}`}
                              >
                                p.{extracted.page} ({Math.round(extracted.confidence * 100)}%)
                              </span>
                            ) : (
                              <span className="font-mono text-moss/70">not found</span>
                            )}
                          </div>
                          <input
                            type="text"
                            value={currentVal}
                            placeholder={placeholder}
                            onChange={(e) => {
                              const nextVal = e.target.value;
                              setHeaderOverrides((prev) => ({ ...prev, [key]: nextVal }));
                            }}
                            className="w-full h-6 rounded-sm border border-border bg-surface px-2 font-mono text-[11px] text-ink focus:outline-none focus:border-forest"
                          />
                        </label>
                      );
                    })}
                  </div>

                  {Object.keys(headerOverrides).length > 0 && (
                    <div className="flex items-center justify-end gap-2">
                      <button
                        type="button"
                        onClick={() => {
                          setHeaderOverrides({});
                          if (file) void runPreview(file, selectedTable, { hdrOverrides: {} });
                        }}
                        className="h-6 px-2 rounded-sm border border-border bg-surface text-[10.5px] font-semibold text-moss hover:text-ink"
                      >
                        Reset Header Edits
                      </button>
                      <button
                        type="button"
                        disabled={busy || !file}
                        onClick={() => {
                          if (file) void runPreview(file, selectedTable, { hdrOverrides: headerOverrides });
                        }}
                        className="h-6 px-2.5 rounded-sm border border-forest bg-sage-soft text-[10.5px] font-semibold text-canopy hover:bg-forest hover:text-white disabled:opacity-45"
                      >
                        Apply Header Overrides
                      </button>
                    </div>
                  )}
                </div>
              )}

              {(duplicateErrors.length > 0 || missingRequired.length > 0) && (
                <div className="shrink-0 border-b border-warning/30 bg-warning-soft px-3 py-1.5 text-[11px] text-warning space-y-0.5">
                  {duplicateErrors.map((msg) => (
                    <div key={msg} className="text-danger font-medium">
                      {msg}
                    </div>
                  ))}
                  {missingRequired.length > 0 && (
                    <div>
                      Map required column(s): <strong className="font-mono">{missingRequired.join(', ')}</strong>
                    </div>
                  )}
                </div>
              )}

              <div className="flex-1 overflow-auto wb-scroll">
                <table className="w-full border-collapse text-left text-[11.5px]">
                  <thead className="sticky top-0 z-10 bg-surface-muted border-b border-border text-[10.5px] uppercase tracking-wider text-moss">
                    <tr>
                      <th className="px-3 py-1.5 border-r border-border-light font-semibold">Canonical Field</th>
                      <th className="px-3 py-1.5 border-r border-border-light font-semibold w-24">Rule</th>
                      <th className="px-3 py-1.5 border-r border-border-light font-semibold">Sample Value</th>
                      <th className="px-3 py-1.5 font-semibold w-64">Mapped Source Column</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border-light">
                    {(requiredOnly
                      ? preview.required_columns
                      : [...preview.required_columns, ...preview.optional_columns]
                    ).map((canon) => {
                      const isReq = preview.required_columns.includes(canon);
                      const selectedSrc = mapping[canon] || UNMAPPED;
                      const promotedHint = selectedSrc === UNMAPPED ? getPromotedHint(canon) : null;
                      return (
                        <tr key={canon} className="hover:bg-ivory">
                          <td className="px-3 py-1.5 border-r border-border-light font-mono font-semibold text-ink">
                            {canon}
                          </td>
                          <td className="px-3 py-1.5 border-r border-border-light">
                            {isReq ? (
                              <span className="inline-block rounded-xs border border-danger/30 bg-danger-soft px-1.5 py-0.5 text-[10px] font-semibold text-danger">
                                Required
                              </span>
                            ) : (
                              <span className="text-[10.5px] text-moss">Optional</span>
                            )}
                          </td>
                          <td className="px-3 py-1.5 border-r border-border-light font-mono text-moss max-w-xs truncate">
                            {selectedSrc !== UNMAPPED ? (
                              preview.sample_values[selectedSrc]
                            ) : promotedHint ? (
                              <span className="text-forest font-medium" title={promotedHint}>
                                {promotedHint}
                              </span>
                            ) : (
                              '—'
                            )}
                          </td>
                          <td className="px-3 py-1">
                            <select
                              value={selectedSrc}
                              onChange={(e) => setMapping((prev) => ({ ...prev, [canon]: e.target.value }))}
                              className="w-full h-7 rounded-sm border border-border bg-surface px-2 font-mono text-[11px] text-ink focus:outline-none focus:border-forest"
                            >
                              <option value={UNMAPPED}>&mdash; Not mapped &mdash;</option>
                              {preview.raw_columns.map((raw) => (
                                <option key={raw} value={raw}>
                                  {raw}
                                </option>
                              ))}
                            </select>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
