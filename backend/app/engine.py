"""Chooses between the built-in rules and optional Claude mode.

The rules always run when AI is off or unavailable, and they are the fallback
whenever a Claude call fails, so the app never depends on having credits.
"""

import logging
import os
from typing import Dict, List, Optional, Tuple

from . import explain, llm
from .rules_mapper import column_samples, rule_map_columns

log = logging.getLogger("bdx.engine")

REVIEW_THRESHOLD = float(os.getenv("BDX_REVIEW_THRESHOLD", "0.8"))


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


def propose_mapping(df, template: Optional[Dict[str, str]], use_ai: bool) -> Tuple[List[dict], str, Optional[str]]:
    """Returns (mappings, engine, ai_error). engine: "rules", "claude" or "template".
    template: source column -> standard field ("" = confirmed unmapped)."""
    samples = column_samples(df)
    template = template or {}
    rest = [c for c in samples if c not in template]

    engine, error, proposed = "template", None, []
    if rest:
        engine = "rules"
        if use_ai and llm.ai_available():
            try:
                proposed = llm.llm_map_columns({c: samples[c] for c in rest})
                engine = "claude"
            except Exception as e:  # noqa: BLE001  any API, auth, credit or network failure
                log.warning("Claude mapping failed, using built-in rules: %s", e)
                error = f"{type(e).__name__}: {e}"
        if engine == "rules":
            proposed = rule_map_columns(df, rest)

    by_col = {m["source_column"]: m for m in proposed}
    mappings = []
    for col in samples:
        if col in template:
            m = {"source_column": col, "target_field": template[col] or None, "confidence": 1.0,
                 "reason": "Confirmed earlier for this MGA (saved template).", "source": "template"}
        else:
            m = {**by_col[col], "source": engine}
        m["samples"] = samples[col][:5]
        mappings.append(m)
    mappings = resolve_conflicts(mappings)
    for m in mappings:
        m["needs_review"] = m["source"] != "template" and m["confidence"] < REVIEW_THRESHOLD
    return mappings, engine, error


def summarize(groups: List[dict], stats: dict, use_ai: bool) -> Tuple[dict, str, Optional[str]]:
    """Returns (summary, engine, ai_error). summary: {"overview", "groups": [{group_id, explanation, suggested_fix}]}"""
    rules = explain.rules_summary(groups, stats)
    if not groups or not (use_ai and llm.ai_available()):
        return rules, "rules", None
    try:
        data = llm.llm_summarize(groups, stats)
        by_id = {g["group_id"]: g for g in data["groups"]}
        data["groups"] = [{**rules["groups"][i], **by_id.get(i, {}), "group_id": i} for i in range(len(groups))]
        return data, "claude", None
    except Exception as e:  # noqa: BLE001
        log.warning("Claude summary failed, using built-in explanations: %s", e)
        return rules, "rules", f"{type(e).__name__}: {e}"
