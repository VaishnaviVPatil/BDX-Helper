"""BDX Copilot API."""

import logging
import os
from typing import Dict, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel

from . import engine, llm, reports, storage
from .parsing import read_table
from .schema import FIELDS_BY_NAME, STANDARD_SCHEMA
from .validation import group_issues, validate

logging.basicConfig(level=logging.INFO)

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_ISSUES_IN_RESPONSE = 2000

app = FastAPI(title="BDX Copilot API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.getenv("FRONTEND_ORIGINS", "http://localhost:3000").split(",")],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/ai")
def ai_status():
    """Whether Claude mode can be offered. The built-in rules never need it."""
    return {"available": llm.ai_available(), "model": llm.MODEL, "setting": llm.AI_SETTING}


@app.get("/api/schema")
def schema():
    return [{"name": f.name, "label": f.label, "type": f.type, "required": f.required, "cde": f.cde,
             "description": f.description, "enum": f.enum, "allowed": f.allowed} for f in STANDARD_SCHEMA]


@app.post("/api/uploads")
async def upload(file: UploadFile = File(...), mga: Optional[str] = Form(None), use_ai: bool = Form(False)):
    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File is larger than 20 MB.")
    try:
        df = read_table(file.filename or "upload.csv", content)
    except Exception as e:  # noqa: BLE001  pandas raises many types for bad files
        raise HTTPException(400, f"Could not read the file: {e}")
    if df.empty or len(df.columns) == 0:
        raise HTTPException(400, "The file has no data rows.")

    mga = (mga or "").strip()
    template = storage.get_template(mga)
    mappings, used, ai_error = engine.propose_mapping(df, template, use_ai)
    upload_id = storage.new_upload({"filename": file.filename, "mga": mga, "df": df})
    return {
        "upload_id": upload_id,
        "filename": file.filename,
        "mga": mga,
        "rows": len(df),
        "columns": list(df.columns),
        "preview": df.head(8).to_dict(orient="records"),
        "mappings": mappings,
        "engine": used,
        "ai_error": ai_error,
        "template_used": bool(template),
        "review_threshold": engine.REVIEW_THRESHOLD,
    }


class ValidateRequest(BaseModel):
    mapping: Dict[str, Optional[str]]  # source column -> standard field, or null for unmapped
    save_template: bool = True
    use_ai: bool = False


@app.post("/api/uploads/{upload_id}/validate")
def run_validation(upload_id: str, body: ValidateRequest):
    rec = storage.get_upload(upload_id)
    if rec is None:
        raise HTTPException(404, "Upload not found. It may have expired; upload the file again.")
    df = rec["df"]

    field_to_col: Dict[str, str] = {}
    for col, field in body.mapping.items():
        if col not in df.columns:
            raise HTTPException(400, f"Unknown source column: {col}")
        if field:
            if field not in FIELDS_BY_NAME:
                raise HTTPException(400, f"Unknown standard field: {field}")
            if field in field_to_col:
                raise HTTPException(400, f"'{field}' is mapped from both '{field_to_col[field]}' and '{col}'.")
            field_to_col[field] = col

    result = validate(df, field_to_col)
    groups = group_issues(result["issues"])
    summary, summary_engine, summary_error = engine.summarize(groups, result["stats"], body.use_ai)
    by_id = {g["group_id"]: g for g in summary["groups"]}
    for i, g in enumerate(groups):
        g["explanation"] = by_id.get(i, {}).get("explanation")
        g["suggested_fix"] = by_id.get(i, {}).get("suggested_fix")

    if body.save_template and rec["mga"]:
        storage.save_template(rec["mga"], {c: (f or "") for c, f in body.mapping.items()})

    rec.update(mapping=field_to_col, result=result, groups=groups, summary=summary)
    return {
        "stats": result["stats"],
        "overview": summary["overview"],
        "groups": groups,
        "issues": result["issues"][:MAX_ISSUES_IN_RESPONSE],
        "issues_truncated": len(result["issues"]) > MAX_ISSUES_IN_RESPONSE,
        "summary_engine": summary_engine,
        "ai_error": summary_error,
        "template_saved": bool(body.save_template and rec["mga"]),
    }


def _validated(upload_id: str) -> dict:
    rec = storage.get_upload(upload_id)
    if rec is None or "result" not in rec:
        raise HTTPException(404, "Run validation on this upload first.")
    return rec


def _stem(rec) -> str:
    return (rec["filename"] or "bordereau").rsplit(".", 1)[0]


@app.get("/api/uploads/{upload_id}/export/clean.csv")
def export_clean(upload_id: str):
    rec = _validated(upload_id)
    return Response(reports.clean_csv(rec["result"]["clean"]), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{_stem(rec)}_clean.csv"'})


@app.get("/api/uploads/{upload_id}/export/issues.csv")
def export_issues(upload_id: str):
    rec = _validated(upload_id)
    return Response(reports.issues_csv(rec["result"]["issues"]), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{_stem(rec)}_issues.csv"'})


@app.get("/api/uploads/{upload_id}/export/report.pdf")
def export_pdf(upload_id: str):
    rec = _validated(upload_id)
    pdf = reports.report_pdf(rec["filename"], rec["mga"], rec["mapping"], rec["result"]["stats"],
                             rec["groups"], rec["summary"])
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{_stem(rec)}_report.pdf"'})


@app.get("/api/templates")
def templates():
    return storage.list_templates()
