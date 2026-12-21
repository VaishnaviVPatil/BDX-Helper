"""Exports: the cleaned file and the validation report (CSV and PDF)."""

import io
from datetime import datetime, timezone

import pandas as pd
from fpdf import FPDF

_PDF_SAFE = str.maketrans({"≠": "!=", "→": "->", "−": "-", "–": "-", "—": "-", "×": "x", "’": "'",
                           "‘": "'", "“": '"', "”": '"', "…": "...", "≤": "<=", "≥": ">="})


def _pdf_text(s) -> str:
    return str(s).translate(_PDF_SAFE).encode("latin-1", "replace").decode("latin-1")


def clean_csv(clean_df: pd.DataFrame) -> bytes:
    out = clean_df.copy()
    for col in out.columns:
        out[col] = out[col].map(lambda v: "" if v is None or (isinstance(v, float) and pd.isna(v)) else v)
    return out.to_csv(index=False).encode("utf-8")


def issues_csv(issues: list) -> bytes:
    cols = ["row", "severity", "rule", "field", "value", "message", "hint"]
    return pd.DataFrame(issues, columns=cols).to_csv(index=False).encode("utf-8")


def report_pdf(filename: str, mga: str, mapping: dict, stats: dict, groups: list, summary: dict) -> bytes:
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    w = pdf.epw

    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(w, 10, "BDX Copilot - validation report", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(90)
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    pdf.cell(w, 5, _pdf_text(f"File: {filename}   MGA: {mga or '-'}   Generated: {generated}"),
             new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(0)
    pdf.ln(4)

    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(w, 7, "Summary", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    pdf.multi_cell(w, 5, _pdf_text(summary.get("overview", "")), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    pdf.multi_cell(w, 5, _pdf_text(
        f"Rows: {stats['rows']}   Clean: {stats['rows_ok']}   With warnings: {stats['rows_with_warnings']}   "
        f"With errors: {stats['rows_with_errors']}   Errors: {stats['errors']}   Warnings: {stats['warnings']}"),
        new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    if stats.get("control_totals"):
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(w, 7, "Control totals", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 9)
        with pdf.table(col_widths=(20, 30, 30, 30, 30), text_align=("LEFT", "RIGHT", "RIGHT", "RIGHT", "RIGHT")) as t:
            t.row(["Currency", "Gross premium", "Commission", "Net premium", "Tax"])
            for ccy, tot in sorted(stats["control_totals"].items()):
                t.row([ccy] + [f"{tot.get(k, 0):,.2f}" for k in
                               ("gross_premium", "commission_amount", "net_premium", "tax_amount")])
        pdf.ln(3)

    completeness = stats.get("cde_completeness") or {}
    if completeness:
        from .schema import FIELDS_BY_NAME
        gaps = sorted((v, f) for f, v in completeness.items() if v < 1)
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(w, 7, "Required field (CDE) completeness", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 9)
        pdf.multi_cell(w, 4.5, _pdf_text(f"{len(completeness) - len(gaps)} of {len(completeness)} required fields "
                                         "are fully populated and valid."), new_x="LMARGIN", new_y="NEXT")
        if gaps:
            with pdf.table(col_widths=(60, 25), text_align=("LEFT", "RIGHT")) as t:
                t.row(["Field", "Complete"])
                for v, f in gaps:
                    t.row([_pdf_text(FIELDS_BY_NAME[f].label), f"{v:.0%}"])
        pdf.ln(3)

    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(w, 7, "Issues and suggested fixes", new_x="LMARGIN", new_y="NEXT")
    if not groups:
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(w, 6, "No issues found.", new_x="LMARGIN", new_y="NEXT")
    by_id = {g["group_id"]: g for g in summary.get("groups", [])}
    for i, g in enumerate(groups):
        expl = by_id.get(i, {})
        pdf.set_font("Helvetica", "B", 10)
        pdf.set_text_color(170, 30, 30) if g["severity"] == "error" else pdf.set_text_color(160, 100, 0)
        pdf.multi_cell(w, 5, _pdf_text(f"[{g['severity'].upper()}] {g['title']} - {g['count']}"),
                       new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(0)
        pdf.set_font("Helvetica", "", 9)
        if expl.get("explanation"):
            pdf.multi_cell(w, 4.5, _pdf_text(expl["explanation"]), new_x="LMARGIN", new_y="NEXT")
        if expl.get("suggested_fix"):
            pdf.multi_cell(w, 4.5, _pdf_text("Fix: " + expl["suggested_fix"]), new_x="LMARGIN", new_y="NEXT")
        rows = g["rows"][:30]
        if rows:
            more = f" (+{len(g['rows']) - 30} more)" if len(g["rows"]) > 30 else ""
            pdf.set_text_color(90)
            pdf.multi_cell(w, 4.5, _pdf_text("Rows: " + ", ".join(map(str, rows)) + more),
                           new_x="LMARGIN", new_y="NEXT")
            pdf.set_text_color(0)
        pdf.ln(2)

    pdf.ln(2)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(w, 7, "Column mapping used", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    with pdf.table(col_widths=(50, 50)) as t:
        t.row(["Standard field", "Source column"])
        from .schema import FIELDS_BY_NAME
        for field, col in mapping.items():
            t.row([_pdf_text(FIELDS_BY_NAME[field].label), _pdf_text(col)])

    buf = io.BytesIO()
    pdf.output(buf)
    return buf.getvalue()
