export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export type SchemaField = {
  name: string;
  label: string;
  cde: boolean;
  allowed: string[] | null;
  type: string;
  required: boolean;
  description: string;
  enum: string[] | null;
};

export type Mapping = {
  source_column: string;
  target_field: string | null;
  confidence: number;
  reason: string;
  source: "rules" | "claude" | "template";
  samples: string[];
  needs_review: boolean;
};

export type UploadResult = {
  upload_id: string;
  filename: string;
  mga: string;
  rows: number;
  columns: string[];
  preview: Record<string, string>[];
  mappings: Mapping[];
  engine: "rules" | "claude" | "template";
  ai_error: string | null;
  template_used: boolean;
  review_threshold: number;
};

export type IssueGroup = {
  rule: string;
  hint: string | null;
  severity: "error" | "warning";
  title: string;
  count: number;
  rows: number[];
  examples: { row: number | null; field: string | null; value: string | null; message: string }[];
  explanation: string | null;
  suggested_fix: string | null;
};

export type Issue = {
  rule: string;
  severity: "error" | "warning";
  row: number | null;
  field: string | null;
  value: string | null;
  message: string;
  hint: string | null;
};

export type ValidationResult = {
  stats: {
    rows: number;
    rows_ok: number;
    rows_with_warnings: number;
    rows_with_errors: number;
    errors: number;
    warnings: number;
    control_totals: Record<string, Record<string, number>>;
    date_formats: Record<string, string | null>;
    cde_completeness: Record<string, number>;
  };
  overview: string;
  groups: IssueGroup[];
  issues: Issue[];
  issues_truncated: boolean;
  summary_engine: "claude" | "rules";
  ai_error: string | null;
  template_saved: boolean;
};

async function handle<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body?.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {}
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export type AiStatus = { available: boolean; model: string; setting: string };

export async function getAiStatus(): Promise<AiStatus> {
  return handle(await fetch(`${API_URL}/api/ai`));
}

export async function getSchema(): Promise<SchemaField[]> {
  return handle(await fetch(`${API_URL}/api/schema`));
}

export async function uploadFile(file: File, mga: string, useAi: boolean): Promise<UploadResult> {
  const form = new FormData();
  form.append("file", file);
  if (mga) form.append("mga", mga);
  form.append("use_ai", String(useAi));
  return handle(await fetch(`${API_URL}/api/uploads`, { method: "POST", body: form }));
}

export async function runValidation(
  uploadId: string,
  mapping: Record<string, string | null>,
  saveTemplate: boolean,
  useAi: boolean,
): Promise<ValidationResult> {
  return handle(
    await fetch(`${API_URL}/api/uploads/${uploadId}/validate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mapping, save_template: saveTemplate, use_ai: useAi }),
    }),
  );
}

export const exportUrl = (uploadId: string, kind: "clean.csv" | "issues.csv" | "report.pdf") =>
  `${API_URL}/api/uploads/${uploadId}/export/${kind}`;
