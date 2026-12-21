"""The two places the LLM is used: proposing column mappings and explaining issues.

Both use structured (JSON schema) outputs so the app gets objects, not prose to
scrape. Both fall back to deterministic code when the API isn't reachable, so the
app still works offline and the evaluation can compare the two.
"""

import json
import logging
import os
from typing import Dict, List, Optional, Tuple

import anthropic
from rapidfuzz import fuzz

from .schema import STANDARD_SCHEMA

log = logging.getLogger("bdx.llm")

MODEL = os.getenv("BDX_MODEL", "claude-opus-5-6")
EFFORT = os.getenv("BDX_EFFORT", "medium")
UNMAPPED = "UNMAPPED"
REVIEW_THRESHOLD = float(os.getenv("BDX_REVIEW_THRESHOLD", "0.8"))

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


def column_samples(df, per_column: int = 8) -> Dict[str, List[str]]:
    samples = {}
    for col in df.columns:
        vals = [v for v in df[col].tolist() if v != ""]
        seen, out = set(), []
        for v in vals:
            if v not in seen:
                seen.add(v)
                out.append(v[:60])
            if len(out) >= per_column:
                break
        samples[col] = out
    return samples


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


def _norm(s: str) -> str:
    return " ".join("".join(ch if ch.isalnum() else " " for ch in s.lower()).split())


def heuristic_map_columns(samples: Dict[str, List[str]]) -> List[dict]:
    """Offline baseline: fuzzy-match headers against field names and hints."""
    result = []
    for col in samples:
        best, best_score = None, 0.0
        for f in STANDARD_SCHEMA:
            for cand in [_norm(c) for c in [f.name, f.label] + f.hints]:
                score = max(fuzz.token_sort_ratio(_norm(col), cand), fuzz.ratio(_norm(col), cand))
                if score > best_score:
                    best, best_score = f.name, score
        mapped = best if best_score >= 70 else None
        result.append({
            "source_column": col,
            "target_field": mapped,
            "confidence": round(best_score / 100, 2) if mapped else 0.0,
            "reason": f"Header text resembles '{best}' ({best_score:.0f}% match)." if mapped
            else "No standard field has a similar name.",
        })
    return result


def resolve_conflicts(mappings: List[dict]) -> List[dict]:
    """Enforce one source column per standard field, keeping the most confident."""
    winner: Dict[str, dict] = {}
    for m in mappings:
        t = m["target_field"]
        if t and (t not in winner or m["confidence"] > winner[t]["confidence"]):
            winner[t] = m
    for m in mappings:
        t = m["target_field"]
        if t and winner[t] is not m:
            m["reason"] = f"Also looked like '{t}', but '{winner[t]['source_column']}' matched better."
            m["target_field"], m["confidence"] = None, 0.0
    return mappings


def propose_mapping(df, template: Optional[Dict[str, str]] = None) -> Tuple[List[dict], str, Optional[str]]:
    """Returns (mappings, engine, error). template: source column -> standard field (or "")."""
    samples = column_samples(df)
    template = template or {}
    rest ={c: v for c, v in samples.items() if c not in template}

    engine, error, proposed = "template", None, []
    if rest:
        try:
            proposed = llm_map_columns(rest)
            engine = "claude"
        except Exception as e:  # noqa: BLE001  any API/auth/network failure -> offline fallback
            log.warning("LLM mapping unavailable, falling back to fuzzy matching: %s", e)
            proposed = heuristic_map_columns(rest)
            engine, error = "heuristic", f"{type(e).__name__}: {e}"

    by_col = {m["source_column"]: m for m in proposed}
    mappings = []
    for col in samples:
        if col in template:
            t = template[col] or None
            m = {"source_column": col, "target_field": t, "confidence": 1.0,
                 "reason": "Confirmed earlier for this MGA (saved template).", "source": "template"}
        else:
            m = {**by_col[col], "source": engine}
        m["samples"] = samples[col][:5]
        mappings.append(m)
    mappings = resolve_conflicts(mappings)
    for m in mappings:
        m["needs_review"] = m["source"] != "template" and m["confidence"] < REVIEW_THRESHOLD
    return mappings, engine, error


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

FALLBACK_FIXES = {
    "unmapped_required_field": "Map a source column to this field, or ask the MGA to add it.",
    "missing_required": "Ask the MGA to supply the missing values before loading.",
    "invalid_date": "Check the date format used in this column and correct the listed cells.",
    "expiry_before_inception": "Check whether the day and month are swapped, or the dates reversed.",
    "policy_term_out_of_range": "Confirm the policy period with the MGA.",
    "invalid_number": "Remove text from numeric cells and re-key the values.",
    "invalid_currency": "Replace with the ISO 4217 code (e.g. GBP, USD, EUR).",
    "invalid_transaction_type": "Use NB, REN, MTA or CAN.",
    "invalid_country": "Replace with the 2-letter ISO country code.",
    "negative_premium": "Confirm whether these are return premiums and correct the transaction type.",
    "commission_pct_out_of_range": "Check whether commission was entered as a fraction instead of a percentage.",
    "commission_mismatch": "Recalculate commission from gross premium and the commission rate.",
    "net_premium_mismatch": "Recalculate net premium as gross premium minus commission.",
    "premium_exceeds_sum_insured": "Check that sum insured and premium are not in swapped columns.",
    "duplicate_row": "Remove the duplicated rows.",
    "duplicate_policy": "Confirm with the MGA whether these are genuine separate transactions.",
    "ambiguous_date_format": "Confirm with the MGA whether dates are day-first or month-first.",
    "placeholder_value": "Ask the MGA for the real value; placeholders like N/A or TBC count as missing.",
    "mixed_date_format": "Re-key these dates in the same format as the rest of the column.",
    "abbreviated_number": "Write amounts in full (1000000, not 1M) so they load without interpretation.",
    "invalid_choice": "Use one of the allowed options for this field.",
    "not_allowed_value": "Use a value from the allowed list, or add it to the list if it is valid.",
    "invalid_state": "Use the 2-letter USPS state code (e.g. CA, NY, TX).",
    "invalid_postal_code": "Use a 5-digit ZIP or ZIP+4 (12345-6789).",
    "postal_code_lost_leading_zero": "Restore the leading zero and store ZIP codes as text in the source file.",
    "invalid_industry_code": "Check the NAICS (2-6 digit) or SIC (4 digit) code.",
    "transaction_date_in_future": "Check the transaction date; it should not be after the bordereau date.",
    "transaction_date_after_expiry": "Check the transaction and expiration dates with the MGA.",
    "transaction_type_conflict": "Align the transaction type with the New / Renewal indicator.",
    "negative_amount": "Limits, attachments, deductibles and risk sizes can't be negative; correct the sign.",
    "share_pct_out_of_range": "Enter share as a percentage above 0 and up to 100 (e.g. 25, not 0.25).",
    "attachment_inconsistent": "Set attachment to 0 for primary policies and to the underlying limit for excess.",
    "deductible_exceeds_limit": "Check whether the deductible and limit columns are swapped or mis-keyed.",
}


def fallback_summary(groups: List[dict], stats: dict) -> dict:
    overview = (f"{stats['rows']} rows checked: {stats['rows_ok']} clean, {stats['rows_with_warnings']} with warnings, "
                f"{stats['rows_with_errors']} with errors.")
    out = []
    for i, g in enumerate(groups):
        explanation = f"{g['count']} × {g['title'].lower()}."
        if g.get("hint") == "day_month_swapped":
            explanation += " The day and month look swapped."
        out.append({"group_id": i, "explanation": explanation, "suggested_fix": FALLBACK_FIXES.get(g["rule"], "Review the listed rows.")})
    return {"overview": overview, "groups": out}


def summarize_issues(groups: List[dict], stats: dict) -> Tuple[dict, str, Optional[str]]:
    if not groups:
        return {"overview": f"All {stats['rows']} rows passed every check.", "groups": []}, "rules", None
    payload = {
        "file_stats": {k: v for k, v in stats.items() if k != "date_formats"},
        "issue_groups": [
            {"group_id": i, "rule": g["rule"], "title": g["title"], "severity": g["severity"],
             "count": g["count"], "diagnosis_hint": g.get("hint"), "examples": g["examples"]}
            for i, g in enumerate(groups)
        ],
    }
    try:
        data = _structured_call(SUMMARY_SYSTEM, json.dumps(payload, default=str, ensure_ascii=False),
                                SUMMARY_SCHEMA)
        by_id = {g["group_id"]: g for g in data["groups"]}
        fb = fallback_summary(groups, stats)["groups"]
        data["groups"] = [by_id.get(i, fb[i]) | {"group_id": i} for i in range(len(groups))]
        return data, "claude", None
    except Exception as e:  # noqa: BLE001
        log.warning("LLM summary unavailable, using templated text: %s", e)
        return fallback_summary(groups, stats), "rules", f"{type(e).__name__}: {e}"
