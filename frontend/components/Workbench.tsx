"use client";

import { useEffect, useMemo, useState } from "react";
import {
  exportUrl,
  getAiStatus,
  getSchema,
  runValidation,
  uploadFile,
  type AiStatus,
  type IssueGroup,
  type Mapping,
  type SchemaField,
  type UploadResult,
  type ValidationResult,
} from "@/lib/api";

type Step = "upload" | "map" | "results";

export default function Workbench() {
  const [step, setStep] = useState<Step>("upload");
  const [schema, setSchema] = useState<SchemaField[]>([]);
  const [upload, setUpload] = useState<UploadResult | null>(null);
  const [mapping, setMapping] = useState<Record<string, string | null>>({});
  const [confirmed, setConfirmed] = useState<Record<string, boolean>>({});
  const [result, setResult] = useState<ValidationResult | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [ai, setAi] = useState<AiStatus | null>(null);
  const [useAi, setUseAi] = useState(false);

  useEffect(() => {
    getSchema()
      .then(setSchema)
      .catch(() => setError("Can't reach the API. Is the backend running on port 8000?"));
    getAiStatus()
      .then(setAi)
      .catch(() => setAi(null));
  }, []);

  async function onUpload(file: File, mga: string) {
    setError(null);
    setBusy(useAi ? "Reading the file and asking Claude for a mapping…" : "Reading the file and matching columns…");
    try {
      const res = await uploadFile(file, mga, useAi);
      setUpload(res);
      setMapping(Object.fromEntries(res.mappings.map((m) => [m.source_column, m.target_field])));
      setConfirmed({});
      setResult(null);
      setStep("map");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function onValidate(saveTemplate: boolean) {
    if (!upload) return;
    setError(null);
    setBusy(useAi ? "Validating every row; Claude is explaining the issues…" : "Validating every row…");
    try {
      setResult(await runValidation(upload.upload_id, mapping, saveTemplate, useAi));
      setStep("results");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  function reset() {
    setStep("upload");
    setUpload(null);
    setResult(null);
    setError(null);
  }

  return (
    <div className="space-y-6">
      <Steps step={step} />
      {error && (
        <div className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">{error}</div>
      )}
      {busy && (
        <div className="flex items-center gap-3 rounded-md border border-stone-200 bg-white px-4 py-3 text-sm">
          <span className="h-3 w-3 animate-spin rounded-full border-2 border-stone-300 border-t-stone-800" />
          {busy}
        </div>
      )}
      {step === "upload" && (
        <>
          <UploadStep disabled={!!busy} onUpload={onUpload} />
          <AiToggle ai={ai} useAi={useAi} onChange={setUseAi} />
        </>
      )}
      {step === "map" && upload && (
        <MappingStep
          upload={upload}
          schema={schema}
          mapping={mapping}
          confirmed={confirmed}
          disabled={!!busy}
          onChange={(col, field) => {
            setMapping((m) => ({ ...m, [col]: field }));
            setConfirmed((c) => ({ ...c, [col]: true }));
          }}
          onConfirm={(col) => setConfirmed((c) => ({ ...c, [col]: true }))}
          onConfirmAll={(cols) => setConfirmed((c) => ({ ...c, ...Object.fromEntries(cols.map((col) => [col, true])) }))}
          onValidate={onValidate}
          onBack={reset}
        />
      )}
      {step === "results" && upload && result && (
        <ResultsStep
          upload={upload}
          result={result}
          schema={schema}
          onBackToMapping={() => setStep("map")}
          onNewFile={reset}
        />
      )}
    </div>
  );
}

function Steps({ step }: { step: Step }) {
  const items: [Step, string][] = [
    ["upload", "1. Upload"],
    ["map", "2. Review mapping"],
    ["results", "3. Issues & export"],
  ];
  return (
    <ol className="flex gap-2 text-sm">
      {items.map(([key, label]) => (
        <li
          key={key}
          className={`rounded-full px-3 py-1 ${
            key === step ? "bg-stone-900 text-white" : "bg-stone-200/70 text-stone-600"
          }`}
        >
          {label}
        </li>
      ))}
    </ol>
  );
}

function UploadStep({ disabled, onUpload }: { disabled: boolean; onUpload: (f: File, mga: string) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [mga, setMga] = useState("");
  const [dragging, setDragging] = useState(false);

  return (
    <section className="rounded-lg border border-stone-200 bg-white p-6">
      <label
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          if (e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]);
        }}
        className={`flex cursor-pointer flex-col items-center justify-center rounded-md border-2 border-dashed px-6 py-12 text-center transition ${
          dragging ? "border-stone-800 bg-stone-50" : "border-stone-300 hover:border-stone-500"
        }`}
      >
        <input
          type="file"
          accept=".csv,.xlsx,.xls,.txt"
          className="sr-only"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
        />
        <span className="font-medium">{file ? file.name : "Drop a bordereau here, or click to choose"}</span>
        <span className="mt-1 text-sm text-stone-500">CSV or Excel, up to 20 MB. Use synthetic data only.</span>
      </label>
      <div className="mt-5 flex flex-wrap items-end gap-4">
        <label className="flex flex-col gap-1 text-sm">
          <span className="text-stone-600">MGA name (optional; reuses mappings you confirmed before)</span>
          <input
            value={mga}
            onChange={(e) => setMga(e.target.value)}
            placeholder="e.g. Northbridge Underwriting"
            className="w-80 rounded-md border border-stone-300 px-3 py-2"
          />
        </label>
        <button
          disabled={!file || disabled}
          onClick={() => file && onUpload(file, mga)}
          className="rounded-md bg-stone-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-40"
        >
          Map columns
        </button>
      </div>
    </section>
  );
}

function ConfidenceBadge({ m }: { m: Mapping }) {
  if (m.source === "template")
    return <span className="rounded bg-sky-100 px-2 py-0.5 text-xs text-sky-800">Saved template</span>;
  if (!m.target_field) return <span className="text-xs text-stone-400">–</span>;
  const pct = Math.round(m.confidence * 100);
  const tone = m.needs_review ? "bg-amber-100 text-amber-900" : "bg-emerald-100 text-emerald-800";
  return <span className={`rounded px-2 py-0.5 text-xs tabular-nums ${tone}`}>{pct}%</span>;
}

function MappingStep({
  upload,
  schema,
  mapping,
  confirmed,
  disabled,
  onChange,
  onConfirm,
  onConfirmAll,
  onValidate,
  onBack,
}: {
  upload: UploadResult;
  schema: SchemaField[];
  mapping: Record<string, string | null>;
  confirmed: Record<string, boolean>;
  disabled: boolean;
  onChange: (col: string, field: string | null) => void;
  onConfirm: (col: string) => void;
  onConfirmAll: (cols: string[]) => void;
  onValidate: (saveTemplate: boolean) => void;
  onBack: () => void;
}) {
  const [saveTemplate, setSaveTemplate] = useState(true);
  const pending = upload.mappings.filter((m) => m.needs_review && !confirmed[m.source_column]);

  const usage = useMemo(() => {
    const u: Record<string, string[]> = {};
    for (const [col, f] of Object.entries(mapping)) if (f) (u[f] ??= []).push(col);
    return u;
  }, [mapping]);
  const clashes = Object.entries(usage).filter(([, cols]) => cols.length > 1);
  const missingRequired = schema.filter((f) => f.required && !usage[f.name]);

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-sm text-stone-600">
          <span className="font-medium text-stone-900">{upload.filename}</span> · {upload.rows} rows ·{" "}
          {upload.columns.length} columns · mapped by{" "}
          {upload.engine === "claude" ? "Claude" : upload.engine === "template" ? "saved template" : "built-in rules"}
        </p>
        <button onClick={onBack} className="text-sm text-stone-500 underline-offset-2 hover:underline">
          Upload a different file
        </button>
      </div>
      {upload.ai_error && (
        <div className="rounded-md border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          The Claude call failed, so these mappings come from the built-in rules instead.
          <span className="mt-1 block font-mono text-xs opacity-70">{upload.ai_error}</span>
        </div>
      )}

      <div className="overflow-x-auto rounded-lg border border-stone-200 bg-white">
        <table className="w-full text-sm">
          <thead className="bg-stone-50 text-left text-xs uppercase tracking-wide text-stone-500">
            <tr>
              <th className="px-4 py-2 font-medium">Source column</th>
              <th className="px-4 py-2 font-medium">Sample values</th>
              <th className="px-4 py-2 font-medium">Standard field</th>
              <th className="px-4 py-2 font-medium">Confidence</th>
              <th className="px-4 py-2 font-medium">Why</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-stone-100">
            {upload.mappings.map((m) => {
              const col = m.source_column;
              const needsClick = m.needs_review && !confirmed[col];
              const clash = mapping[col] && (usage[mapping[col]!]?.length ?? 0) > 1;
              return (
                <tr key={col} className={needsClick ? "bg-amber-50/60" : ""}>
                  <td className="px-4 py-2 font-medium">{col}</td>
                  <td className="max-w-56 px-4 py-2 font-mono text-xs text-stone-500">
                    <span className="line-clamp-2">{m.samples.slice(0, 3).join(" · ")}</span>
                  </td>
                  <td className="px-4 py-2">
                    <select
                      value={mapping[col] ?? ""}
                      onChange={(e) => onChange(col, e.target.value || null)}
                      className={`w-56 rounded-md border px-2 py-1 ${clash ? "border-red-400" : "border-stone-300"}`}
                    >
                      <option value="">— not mapped —</option>
                      <optgroup label="Required (critical data elements)">
                        {schema
                          .filter((f) => f.required)
                          .map((f) => (
                            <option key={f.name} value={f.name}>
                              {f.label}
                            </option>
                          ))}
                      </optgroup>
                      <optgroup label="Optional">
                        {schema
                          .filter((f) => !f.required)
                          .map((f) => (
                            <option key={f.name} value={f.name}>
                              {f.label}
                            </option>
                          ))}
                      </optgroup>
                    </select>
                  </td>
                  <td className="px-4 py-2">
                    <div className="flex items-center gap-2">
                      <ConfidenceBadge m={m} />
                      {needsClick && (
                        <button
                          onClick={() => onConfirm(col)}
                          className="rounded border border-amber-400 px-2 py-0.5 text-xs text-amber-900 hover:bg-amber-100"
                        >
                          Confirm
                        </button>
                      )}
                      {m.needs_review && confirmed[col] && <span className="text-xs text-emerald-700">✓</span>}
                    </div>
                  </td>
                  <td className="max-w-72 px-4 py-2 text-xs text-stone-500">{m.reason}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-4 rounded-lg border border-stone-200 bg-white px-4 py-3">
        <div className="space-y-1 text-sm">
          {pending.length > 0 && (
            <p className="text-amber-800">
              {pending.length} low-confidence mapping{pending.length > 1 ? "s" : ""} (under{" "}
              {Math.round(upload.review_threshold * 100)}%) need a click to confirm or change.
            </p>
          )}
          {clashes.map(([f, cols]) => (
            <p key={f} className="text-red-700">
              {schema.find((s) => s.name === f)?.label ?? f} is mapped from more than one column: {cols.join(", ")}.
            </p>
          ))}
          {missingRequired.length > 0 && (
            <p className="text-stone-600">
              {missingRequired.length} required field{missingRequired.length > 1 ? "s have" : " has"} no column and
              will be reported as errors: {missingRequired.map((f) => f.label).join(", ")}
            </p>
          )}
          {pending.length === 0 && clashes.length === 0 && missingRequired.length === 0 && (
            <p className="text-emerald-700">Mapping looks complete.</p>
          )}
        </div>
        <div className="flex items-center gap-4">
          {pending.length > 0 && (
            <button
              onClick={() => onConfirmAll(pending.map((m) => m.source_column))}
              className="rounded-md border border-amber-400 px-3 py-2 text-sm text-amber-900 hover:bg-amber-50"
            >
              Confirm all {pending.length} remaining
            </button>
          )}
          {upload.mga && (
            <label className="flex items-center gap-2 text-sm text-stone-600">
              <input type="checkbox" checked={saveTemplate} onChange={(e) => setSaveTemplate(e.target.checked)} />
              Save as template for {upload.mga}
            </label>
          )}
          <button
            disabled={disabled || pending.length > 0 || clashes.length > 0}
            onClick={() => onValidate(saveTemplate && !!upload.mga)}
            className="rounded-md bg-stone-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-40"
          >
            Validate
          </button>
        </div>
      </div>
    </section>
  );
}

function Stat({ label, value, tone }: { label: string; value: number; tone?: string }) {
  return (
    <div className="rounded-lg border border-stone-200 bg-white px-4 py-3">
      <div className="text-xs uppercase tracking-wide text-stone-500">{label}</div>
      <div className={`mt-1 text-2xl font-semibold tabular-nums ${tone ?? ""}`}>{value.toLocaleString()}</div>
    </div>
  );
}

function ResultsStep({
  upload,
  result,
  schema,
  onBackToMapping,
  onNewFile,
}: {
  upload: UploadResult;
  result: ValidationResult;
  schema: SchemaField[];
  onBackToMapping: () => void;
  onNewFile: () => void;
}) {
  const s = result.stats;
  return (
    <section className="space-y-5">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Stat label="Rows" value={s.rows} />
        <Stat label="Clean rows" value={s.rows_ok} tone="text-emerald-700" />
        <Stat label="Rows with warnings" value={s.rows_with_warnings} tone="text-amber-700" />
        <Stat label="Rows with errors" value={s.rows_with_errors} tone="text-red-700" />
      </div>

      <div className="rounded-lg border border-stone-200 bg-white p-5">
        <div className="mb-1 text-xs uppercase tracking-wide text-stone-500">
          Summary · {result.summary_engine === "claude" ? "written by Claude" : "built-in explanations"}
          {result.ai_error && " (Claude call failed)"}
        </div>
        <p className="text-sm leading-relaxed">{result.overview}</p>
        {result.template_saved && (
          <p className="mt-2 text-xs text-sky-700">Mapping saved as a template for {upload.mga}.</p>
        )}
      </div>

      <div className="space-y-3">
        {result.groups.map((g, i) => (
          <GroupCard key={i} group={g} />
        ))}
        {result.groups.length === 0 && (
          <p className="rounded-lg border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-800">
            No issues found.
          </p>
        )}
      </div>

      <CdeCompleteness schema={schema} completeness={s.cde_completeness} />

      {Object.keys(s.control_totals).length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-stone-200 bg-white">
          <table className="w-full text-sm">
            <thead className="bg-stone-50 text-left text-xs uppercase tracking-wide text-stone-500">
              <tr>
                <th className="px-4 py-2 font-medium">Control totals</th>
                <th className="px-4 py-2 text-right font-medium">Gross premium</th>
                <th className="px-4 py-2 text-right font-medium">Commission</th>
                <th className="px-4 py-2 text-right font-medium">Net premium</th>
                <th className="px-4 py-2 text-right font-medium">Tax</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-stone-100 tabular-nums">
              {Object.entries(s.control_totals).map(([ccy, t]) => (
                <tr key={ccy}>
                  <td className="px-4 py-2 font-medium">{ccy}</td>
                  {["gross_premium", "commission_amount", "net_premium", "tax_amount"].map((k) => (
                    <td key={k} className="px-4 py-2 text-right">
                      {(t[k] ?? 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-3">
        <a href={exportUrl(upload.upload_id, "clean.csv")} className="rounded-md bg-stone-900 px-4 py-2 text-sm font-medium text-white">
          Download cleaned file (CSV)
        </a>
        <a href={exportUrl(upload.upload_id, "issues.csv")} className="rounded-md border border-stone-300 bg-white px-4 py-2 text-sm">
          Issues (CSV)
        </a>
        <a href={exportUrl(upload.upload_id, "report.pdf")} className="rounded-md border border-stone-300 bg-white px-4 py-2 text-sm">
          Validation report (PDF)
        </a>
        <span className="flex-1" />
        <button onClick={onBackToMapping} className="text-sm text-stone-500 hover:underline">
          Change mapping
        </button>
        <button onClick={onNewFile} className="text-sm text-stone-500 hover:underline">
          New file
        </button>
      </div>
    </section>
  );
}

function GroupCard({ group: g }: { group: IssueGroup }) {
  const [open, setOpen] = useState(false);
  const isError = g.severity === "error";
  return (
    <div className={`rounded-lg border bg-white p-4 ${isError ? "border-red-200" : "border-amber-200"}`}>
      <div className="flex items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <span
              className={`rounded px-1.5 py-0.5 text-[11px] font-semibold uppercase ${
                isError ? "bg-red-100 text-red-800" : "bg-amber-100 text-amber-900"
              }`}
            >
              {g.severity}
            </span>
            <span className="font-medium">{g.title}</span>
            <span className="text-sm tabular-nums text-stone-500">× {g.count}</span>
          </div>
          {g.explanation && <p className="mt-2 text-sm">{g.explanation}</p>}
          {g.suggested_fix && (
            <p className="mt-1 text-sm text-stone-600">
              <span className="font-medium text-stone-800">Suggested fix: </span>
              {g.suggested_fix}
            </p>
          )}
        </div>
        <button onClick={() => setOpen(!open)} className="shrink-0 text-xs text-stone-500 hover:underline">
          {open ? "Hide rows" : "Show rows"}
        </button>
      </div>
      {open && (
        <div className="mt-3 space-y-1 border-t border-stone-100 pt-3 font-mono text-xs text-stone-600">
          {g.examples.map((e, i) => (
            <div key={i}>
              {e.row !== null ? `Row ${e.row}: ` : ""}
              {e.message}
            </div>
          ))}
          {g.rows.length > g.examples.length && (
            <div className="text-stone-400">
              All rows: {g.rows.slice(0, 60).join(", ")}
              {g.rows.length > 60 ? ` … (+${g.rows.length - 60})` : ""}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function CdeCompleteness({ schema, completeness }: { schema: SchemaField[]; completeness: Record<string, number> }) {
  const fields = schema.filter((f) => f.required && f.name in completeness);
  if (!fields.length) return null;
  const complete = fields.filter((f) => completeness[f.name] === 1).length;
  return (
    <div className="rounded-lg border border-stone-200 bg-white p-5">
      <div className="mb-3 flex items-baseline justify-between">
        <div className="text-xs uppercase tracking-wide text-stone-500">Required field completeness</div>
        <div className="text-sm text-stone-600">
          {complete} of {fields.length} fully populated and valid
        </div>
      </div>
      <div className="grid grid-cols-1 gap-x-8 gap-y-2 sm:grid-cols-2 lg:grid-cols-3">
        {fields.map((f) => {
          const pct = Math.round(completeness[f.name] * 100);
          const tone = pct === 100 ? "bg-emerald-500" : pct >= 95 ? "bg-amber-500" : "bg-red-500";
          return (
            <div key={f.name} className="text-sm">
              <div className="flex justify-between">
                <span>{f.label}</span>
                <span className="tabular-nums text-stone-600">{pct}%</span>
              </div>
              <div className="mt-1 h-1.5 rounded-full bg-stone-100">
                <div className={`h-1.5 rounded-full ${tone}`} style={{ width: `${pct}%` }} />
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function AiToggle({ ai, useAi, onChange }: { ai: AiStatus | null; useAi: boolean; onChange: (v: boolean) => void }) {
  const available = !!ai?.available;
  return (
    <section className="flex flex-wrap items-center justify-between gap-4 rounded-lg border border-stone-200 bg-white px-5 py-4">
      <div className="text-sm">
        <div className="font-medium">
          Checking mode: {useAi && available ? "built-in rules + Claude AI" : "built-in rules (free)"}
        </div>
        <p className="mt-0.5 text-stone-500">
          {available
            ? "Every check runs in code. Turn on Claude to have AI propose the column mapping and write the issue explanations; this uses API credits."
            : "Every check runs in code, with no AI and no credits needed. Claude can be switched on here once Claude API credentials are set up on the server."}
        </p>
      </div>
      <label className={`flex items-center gap-2 text-sm ${available ? "" : "cursor-not-allowed opacity-50"}`}>
        <input
          type="checkbox"
          disabled={!available}
          checked={useAi && available}
          onChange={(e) => onChange(e.target.checked)}
        />
        Use Claude AI{ai?.model && available ? ` (${ai.model})` : ""}
      </label>
    </section>
  );
}
