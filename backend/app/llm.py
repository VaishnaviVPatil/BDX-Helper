"""Optional Claude mode: column mapping and issue explanations by the LLM.

Off unless Claude credentials are present (ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN
or an `ant auth login` profile) and BDX_AI isn't "off". The built-in rules in
rules_mapper.py and explain.py do the same jobs without AI, and every Claude
call falls back to them on failure.

Both calls use structured (JSON schema) outputs, so the app gets objects, not prose.
"""

import json
import logging
import os
from pathlib import Path
from typing import Dict, List, Optional

import anthropic

from .schema import STANDARD_SCHEMA

log = logging.getLogger("bdx.llm")

MODEL = os.getenv("BDX_MODEL", "claude-opus-5-6")
EFFORT = os.getenv("BDX_EFFORT", "medium")
UNMAPPED = "UNMAPPED"
AI_SETTING = os.getenv("BDX_AI", "auto").lower()  # auto | off


def ai_available() -> bool:
    """Whether Claude mode can be offered. Checks for credentials without calling the API."""
    if AI_SETTING == "off":
        return False
    if os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN") or os.getenv("ANTHROPIC_PROFILE"):
        return True
    config = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "anthropic"
    return (config / "credentials").exists() and any((config / "credentials").iterdir())

_client: Optional[anthropic.Anthropic] = None


def client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        # Zero-arg client: ANTHROPIC_API_KEY or an `ant auth login` profile.
        _client = anthropic.Anthropic()
    return _client


def _structured_call(system: str, user: str, schema: dict, max_tokens: int = 16000) -> dict:
    response = client().beta.messages.create(
        model=MODEL,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": schema}},
        # If a safety classifier declines, the API retries on a fallback model in the same call.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    if response.stop_reason != "end_turn":
        # max_tokens, refusal or schema_enforcement_failed: no usable JSON.
        raise RuntimeError(f"Claude returned no usable output (stop_reason={response.stop_reason})")
    text = next(b.text for b in reversed(response.content) if b.type == "text")
    return json.loads(text)


# --------------------------------------------------------------------------- mapping

def _schema_description() -> str:
    lines = []
    for f in STANDARD_SCHEMA:
        req = "required" if f.required else "optional"
        extra = f" Allowed values: {', '.join(f.enum)}." if f.enum else ""
        lines.append(f"- {f.name} [\"{f.label}\"] ({f.type}, {req}): {f.description}{extra}")
    return "\n".join(lines)


MAPPING_SYSTEM = f"""You map columns from insurance premium bordereaux, sent by MGAs to carriers, onto a standard schema.

Standard schema:
{_schema_description()}

For every source column, choose the single best standard field, or {UNMAPPED} if none fits (for example internal IDs, notes or fields the schema doesn't have). Use the sample values as well as the header: a header can be cryptic or misleading, and the values often settle it (dates vs amounts, percentages vs money, ISO codes). Each standard field can receive at most one source column. If two columns compete for one field, give it to the better match and mark the other {UNMAPPED} or map it to its next-best field.

Confidence is your probability that the mapping is correct, from 0 to 1. Use values below 0.8 whenever a reviewer should double-check: ambiguous headers, values that fit more than one field, or a guess based on values alone. Keep reasons to one short sentence a claims or premium analyst would understand."""

MAPPING_SCHEMA = {
    "type": "object",
    "properties": {
        "mappings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "source_column": {"type": "string"},
                    "target_field": {"type": "string", "enum": [f.name for f in STANDARD_SCHEMA] + [UNMAPPED]},
                    "confidence": {"type": "number"},
                    "reason": {"type": "string"},
                },
                "required": ["source_column", "target_field", "confidence", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["mappings"],
    "additionalProperties": False,
}


def llm_map_columns(samples: Dict[str, List[str]]) -> List[dict]:
    user = "Source columns with sample values:\n" + json.dumps(samples, indent=1, ensure_ascii=False)
    data = _structured_call(MAPPING_SYSTEM, user, MAPPING_SCHEMA)
    by_col = {m["source_column"]: m for m in data["mappings"]}
    result = []
    for col in samples:  # keep source order; anything the model skipped becomes unmapped
        m = by_col.get(col) or {"target_field": UNMAPPED, "confidence": 0.0, "reason": "Not returned by the model."}
        result.append({
            "source_column": col,
            "target_field": None if m["target_field"] == UNMAPPED else m["target_field"],
            "confidence": max(0.0, min(1.0, float(m["confidence"]))),
            "reason": m["reason"],
        })
    return result


# --------------------------------------------------------------------------- summary

SUMMARY_SYSTEM = """You help insurance data analysts fix premium bordereaux. You receive validation results produced by a deterministic rules engine: issue groups with counts, example rows and, sometimes, a diagnosis hint computed by code (for example day_month_swapped).

Explain each group in plain English for an analyst who will fix the file, and suggest the most likely fix. Lead with the count and the likely cause, e.g. "14 rows have expiry before inception; the day and month look swapped." Base causes on the examples and hints; when the cause is unclear, say what to check rather than guessing. Never claim a row is fine or invent issues: the rules engine is the source of truth. Keep each explanation and each fix to one or two sentences. The overview is two or three sentences on the overall state of the file and what to fix first."""

SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {
        "overview": {"type": "string"},
        "groups": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "group_id": {"type": "integer"},
                    "explanation": {"type": "string"},
                    "suggested_fix": {"type": "string"},
                },
                "required": ["group_id", "explanation", "suggested_fix"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["overview", "groups"],
    "additionalProperties": False,
}

def llm_summarize(groups: List[dict], stats: dict) -> dict:
    payload = {
        "file_stats": {k: v for k, v in stats.items() if k not in ("date_formats", "cde_completeness")},
        "issue_groups": [
            {"group_id": i, "rule": g["rule"], "title": g["title"], "severity": g["severity"],
             "count": g["count"], "diagnosis_hint": g.get("hint"), "examples": g["examples"]}
            for i, g in enumerate(groups)
        ],
    }
    return _structured_call(SUMMARY_SYSTEM, json.dumps(payload, default=str, ensure_ascii=False), SUMMARY_SCHEMA)
