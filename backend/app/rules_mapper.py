"""Built-in column mapper: no AI, no credits.

Each (source column, standard field) pair gets two scores:
  - name:   how closely the header matches the field's label, name or known spellings,
  - values: whether the column's contents look like that field (dates, numbers,
            USPS states, ZIPs, currency codes, Claims Made/Occurrence, P/X, ...).
Values act as a gate (a column of dates can't be Limits) and, for fields with
recognisable contents, as evidence on their own: a column called "Trigger"
holding CM/OCC is Claims Basis even though the header doesn't say so.
Columns are then assigned greedily, best pair first, one column per field.
"""

import re
from typing import Dict, List, Optional

from rapidfuzz import fuzz

from .parsing import US_ZIP, detect_date_format, parse_abbreviated, parse_date, parse_date_any, parse_number
from .schema import FIELDS_BY_NAME, ISO_CURRENCIES, STANDARD_SCHEMA, US_STATES

MIN_SCORE = 0.55          # below this a column stays unmapped
DISTINCTIVE = {"enum", "state", "postal_code", "currency"}  # types whose values identify the field
CA_POSTAL = re.compile(r"^[A-Z]\d[A-Z] ?\d[A-Z]\d$", re.IGNORECASE)
PLACEHOLDERS = {"N/A", "NA", "#N/A", "TBC", "TBA", "TBD", "-", "--", "?", "NULL", "NONE", "UNKNOWN"}


def _norm(s: str) -> str:
    return " ".join("".join(ch if ch.isalnum() else " " for ch in s.lower()).split())


def _choice_lookup(spec) -> Dict[str, str]:
    lookup = {}
    for canonical, spellings in spec.choices.items():
        lookup[canonical.upper()] = canonical
        for s in spellings:
            lookup[s.upper()] = canonical
    return lookup


_LOOKUPS = {f.name: _choice_lookup(f) for f in STANDARD_SCHEMA if f.choices}
_CANDIDATES = {f.name: sorted({_norm(c) for c in [f.name, f.label] + f.hints}) for f in STANDARD_SCHEMA}


def name_score(header: str, field: str) -> float:
    h = _norm(header)
    if not h:
        return 0.0
    tokens = set(h.split())
    best = 0.0
    for cand in _CANDIDATES[field]:
        if h == cand:
            return 1.0
        s = max(fuzz.token_sort_ratio(h, cand), fuzz.ratio(h, cand)) / 100
        # "Each Occ Limit" contains the whole hint "limit"
        if set(cand.split()) <= tokens:
            s = max(s, 0.85)
        best = max(best, s)
    return best


def profile(values: List[str]) -> dict:
    """What the column's contents look like, as fractions of non-empty values."""
    vals = [v for v in values if v and v.upper() not in PLACEHOLDERS][:300]
    if not vals:
        return {"empty": True}
    n = len(vals)
    fmt = detect_date_format(vals)
    upper = [" ".join(v.upper().replace("_", " ").split()) for v in vals]

    def frac(pred):
        return sum(1 for v in vals if pred(v)) / n

    nums = [parse_number(v)[0] if parse_number(v)[1] else parse_abbreviated(v) for v in vals]
    is_num = [x is not None for x in nums]
    return {
        "empty": False,
        "date": frac(lambda v: parse_date(v, fmt) is not None or parse_date_any(v)[0] is not None),
        "number": sum(is_num) / n,
        "percent_range": sum(1 for x in nums if x is not None and 0 <= x <= 100) / n,
        "state": sum(1 for u in upper if u in US_STATES) / n,
        "zip": frac(lambda v: bool(US_ZIP.match(v.removesuffix(".0"))) or bool(CA_POSTAL.match(v))),
        "currency": sum(1 for u in upper if u in ISO_CURRENCIES) / n,
        "alpha2": sum(1 for u in upper if len(u) == 2 and u.isalpha()) / n,
        "enum": {f: sum(1 for u in upper if u in lk) / n for f, lk in _LOOKUPS.items()},
        "distinct": len(set(upper)),
    }


def value_score(p: dict, field: str) -> float:
    """0..1: how well the contents fit the field's type."""
    if p.get("empty"):
        return 0.5  # nothing to go on
    t = FIELDS_BY_NAME[field].type
    if t == "enum":
        return p["enum"][field]
    if t == "state":
        return p["state"]
    if t == "postal_code":
        return p["zip"]
    if t == "currency":
        return p["currency"]
    if t == "country":
        return p["alpha2"]
    if t == "date":
        return p["date"]
    if t == "number":
        return p["number"] * (1 - p["date"])
    if t == "percent":
        return p["percent_range"] * (1 - p["date"])
    # string / industry: anything goes except dates; long free text shouldn't be a 2-letter code
    return 1 - p["date"]


def pair_score(header: str, p: dict, field: str) -> float:
    name = name_score(header, field)
    v = value_score(p, field)
    distinctive = FIELDS_BY_NAME[field].type in DISTINCTIVE
    if v >= 0.9:
        score = name
        if distinctive:
            # recognisable contents count on their own, but stay below the auto-accept line
            score = min(1.0, name + 0.1) if name >= 0.7 else max(name, 0.72)
    elif v >= 0.6:
        score = name * 0.8
    else:
        score = name * 0.2
    return round(score, 3)


def _reason(header: str, field: str, p: dict, score: float) -> str:
    label = FIELDS_BY_NAME[field].label
    name = name_score(header, field)
    v = value_score(p, field)
    if name >= 0.95:
        why = f"Header matches '{label}'"
    elif name >= 0.7:
        why = f"Header is similar to '{label}'"
    else:
        why = f"Header doesn't name '{label}', but the values fit it"
    if v >= 0.9 and not p.get("empty"):
        kind = {"enum": f"{label} values", "state": "US state codes", "postal_code": "postal codes",
                "currency": "currency codes", "date": "dates", "number": "numbers", "percent": "percentages"}
        why += f"; values are {kind.get(FIELDS_BY_NAME[field].type, 'text')}"
    return why + "."


def rule_map_columns(df, columns: Optional[List[str]] = None) -> List[dict]:
    cols = columns if columns is not None else list(df.columns)
    profiles = {c: profile(df[c].tolist()) for c in cols}
    pairs = sorted(
        ((pair_score(c, profiles[c], f.name), c, f.name) for c in cols for f in STANDARD_SCHEMA),
        reverse=True,
    )
    chosen: Dict[str, tuple] = {}
    used_fields = set()
    for score, col, field in pairs:
        if score < MIN_SCORE:
            break
        if col in chosen or field in used_fields:
            continue
        chosen[col] = (field, score)
        used_fields.add(field)

    result = []
    for col in cols:
        if col in chosen:
            field, score = chosen[col]
            result.append({"source_column": col, "target_field": field, "confidence": score,
                           "reason": _reason(col, field, profiles[col], score)})
        else:
            best = max(((pair_score(col, profiles[col], f.name), f.name) for f in STANDARD_SCHEMA))
            reason = "No standard field matches this column."
            if best[0] >= MIN_SCORE:
                reason = f"Looked like '{FIELDS_BY_NAME[best[1]].label}', but another column matched it better."
            result.append({"source_column": col, "target_field": None, "confidence": 0.0, "reason": reason})
    return result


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
