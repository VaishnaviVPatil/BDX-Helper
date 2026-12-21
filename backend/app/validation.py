"""Deterministic validation rules. The LLM never decides whether a row is valid:
every issue here comes from code that can be read, tested and audited.

Checks run in three passes:
  1. raw format, cell by cell (dates, numbers, codes, choices, placeholders),
  2. cross-field logic on each row (dates, money, layers, transaction consistency),
  3. file-level checks (unmapped CDEs, ambiguous date columns, duplicates).
"""

from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from typing import Dict, List, Optional

import pandas as pd

from .parsing import (US_ZIP, detect_date_format, is_ambiguous_day_month, parse_abbreviated, parse_date,
                      parse_date_any, parse_number, swap_day_month)
from .schema import FIELDS_BY_NAME, ISO_CURRENCIES, REQUIRED_FIELDS, US_STATES

# Rule id -> (severity, short title). Titles are shown in the UI and reports.
RULES = {
    # file level
    "unmapped_required_field": ("error", "Required field (CDE) not mapped"),
    "ambiguous_date_format": ("warning", "Date column could be day-first or month-first"),
    # raw format
    "missing_required": ("error", "Missing required value"),
    "placeholder_value": ("error", "Placeholder instead of a real value"),
    "invalid_date": ("error", "Unreadable date"),
    "mixed_date_format": ("warning", "Date in a different format from the rest of its column"),
    "invalid_number": ("error", "Not a number"),
    "abbreviated_number": ("warning", "Amount written in shorthand (K/M)"),
    "invalid_currency": ("error", "Unknown currency code"),
    "invalid_country": ("warning", "Country is not a 2-letter ISO code"),
    "invalid_transaction_type": ("error", "Unknown transaction type"),
    "invalid_choice": ("error", "Value is not one of the allowed options"),
    "not_allowed_value": ("error", "Value is not on the allowed list"),
    "invalid_state": ("error", "Not a valid US state code"),
    "invalid_postal_code": ("error", "Not a valid US ZIP code"),
    "postal_code_lost_leading_zero": ("warning", "ZIP code looks like it lost a leading zero"),
    "invalid_industry_code": ("error", "Industry code is not a valid NAICS/SIC length"),
    # cross-field
    "expiry_before_inception": ("error", "Expiration date before effective date"),
    "policy_term_out_of_range": ("warning", "Unusual policy term"),
    "transaction_date_in_future": ("warning", "Transaction date is in the future"),
    "transaction_date_after_expiry": ("warning", "Transaction date after expiration date"),
    "transaction_type_conflict": ("error", "Transaction type contradicts New / Renewal"),
    "negative_amount": ("error", "Negative limit, attachment, deductible or risk size"),
    "negative_premium": ("error", "Negative premium on a non-return transaction"),
    "share_pct_out_of_range": ("error", "Share % out of range"),
    "attachment_inconsistent": ("error", "Attachment doesn't match the primary/excess indicator"),
    "deductible_exceeds_limit": ("warning", "Deductible is larger than the limit"),
    "commission_pct_out_of_range": ("warning", "Commission % out of range"),
    "commission_mismatch": ("warning", "Commission amount does not match commission %"),
    "net_premium_mismatch": ("error", "Net premium does not equal gross minus commission"),
    "premium_exceeds_sum_insured": ("warning", "Premium is larger than the sum insured"),
    "duplicate_row": ("error", "Duplicate row"),
    "duplicate_policy": ("warning", "Same policy and transaction appears more than once"),
}

PLACEHOLDERS = {"N/A", "NA", "#N/A", "TBC", "TBA", "TBD", "-", "--", "?", "NULL", "NONE", "UNKNOWN", "XXX", "."}
RETURN_TYPES = {"CAN", "MTA"}
NON_NEGATIVE = ("limit", "attachment", "deductible", "risk_size", "sum_insured")

MONEY_TOLERANCE = 0.02
MAX_TERM_DAYS = 548  # 18 months
MAX_COMMISSION_PCT = 60


@dataclass
class Issue:
    rule: str
    severity: str
    row: Optional[int]  # 1-based spreadsheet row (header is row 1); None for file-level issues
    field: Optional[str]
    value: Optional[str]
    message: str
    hint: Optional[str] = None  # machine-readable diagnosis, e.g. "day_month_swapped"


def _issue(rule, row, field, value, message, hint=None) -> Issue:
    return Issue(rule, RULES[rule][0], row, field, value, message, hint)


def _choice_lookup(spec) -> Dict[str, str]:
    lookup = {}
    for canonical, spellings in spec.choices.items():
        lookup[canonical.upper()] = canonical
        for s in spellings:
            lookup[s.upper()] = canonical
    return lookup


def validate(df: pd.DataFrame, mapping: Dict[str, str], today: Optional[date] = None) -> dict:
    """Validate a raw string DataFrame under a confirmed mapping.

    mapping: standard field name -> source column name.
    Returns the cleaned standard-schema frame, the issues and file-level stats.
    """
    today = today or date.today()
    issues: List[Issue] = []
    n = len(df)
    sheet_row = lambda i: i + 2  # noqa: E731  header is row 1

    for f in REQUIRED_FIELDS:
        if f not in mapping:
            spec = FIELDS_BY_NAME[f]
            issues.append(_issue("unmapped_required_field", None, f, None,
                                 f"No column is mapped to '{spec.label}', a required field."))

    raw = {f: df[col].tolist() if col in df.columns else [""] * n for f, col in mapping.items()}
    clean: Dict[str, list] = {f.name: [None] * n for f in FIELDS_BY_NAME.values()}
    date_formats = {}

    # Country decides which address rules apply. No country column = US risks.
    countries = [v.strip().upper() for v in raw["country"]] if "country" in raw else [""] * n
    is_us = [c in ("", "US", "USA") for c in countries]

    # MGAs use one date format per file, so decide it from every date column together:
    # a single "01/20/2025" settles that "02/01/2025" in another column is month-first.
    date_fields = [f for f in raw if FIELDS_BY_NAME[f].type == "date"]
    all_dates = [v for f in date_fields for v in raw[f] if v and v.upper() not in PLACEHOLDERS]
    file_fmt = detect_date_format(all_dates)
    if is_ambiguous_day_month(all_dates, file_fmt):
        labels = ", ".join(FIELDS_BY_NAME[f].label for f in date_fields)
        issues.append(_issue("ambiguous_date_format", None, None, file_fmt,
                             f"Every date in this file ({labels}) reads as both day-first and month-first; "
                             f"assumed {file_fmt}. Confirm the format with the MGA.", "confirm_date_format"))

    # ---------------------------------------------------------------- pass 1: raw format
    for fname, values in raw.items():
        spec = FIELDS_BY_NAME[fname]
        label = spec.label
        if spec.type == "date":
            own = [v for v in values if v and v.upper() not in PLACEHOLDERS]
            fits_file = sum(1 for v in own if parse_date(v, file_fmt))
            fmt = file_fmt if fits_file >= len(own) / 2 else detect_date_format(own)
            date_formats[fname] = fmt
        lookup = _choice_lookup(spec) if spec.choices else None
        allowed = {a.upper(): a for a in spec.allowed} if spec.allowed else None

        for i, v in enumerate(values):
            r = sheet_row(i)
            if v == "":
                if spec.required:
                    issues.append(_issue("missing_required", r, fname, v, f"'{label}' is required but empty."))
                continue
            if v.upper() in PLACEHOLDERS:
                if spec.required:
                    issues.append(_issue("placeholder_value", r, fname, v,
                                         f"'{label}' holds the placeholder '{v}' instead of a value."))
                continue

            if spec.type == "date":
                d = parse_date(v, fmt)
                if d is None:
                    d, other = parse_date_any(v, exclude=fmt)
                    if d is not None:
                        issues.append(_issue("mixed_date_format", r, fname, v,
                                             f"'{v}' is written as {other} but the rest of '{label}' uses {fmt}; "
                                             f"read as {d}."))
                    else:
                        issues.append(_issue("invalid_date", r, fname, v, f"Could not read '{v}' as a date."))
                clean[fname][i] = d

            elif spec.type in ("number", "percent"):
                num, ok = parse_number(v)
                if not ok:
                    num = parse_abbreviated(v)
                    if num is not None:
                        issues.append(_issue("abbreviated_number", r, fname, v,
                                             f"'{v}' in '{label}' is shorthand; read as {num:,.0f}."))
                    else:
                        issues.append(_issue("invalid_number", r, fname, v, f"'{v}' in '{label}' is not a number."))
                clean[fname][i] = num

            elif spec.type == "currency":
                code = v.upper()
                if code not in ISO_CURRENCIES:
                    issues.append(_issue("invalid_currency", r, fname, v,
                                         f"'{v}' is not a recognised ISO 4217 currency code."))
                clean[fname][i] = code

            elif spec.type == "country":
                code = v.upper()
                if code == "USA":
                    code = "US"
                elif len(code) != 2 or not code.isalpha():
                    issues.append(_issue("invalid_country", r, fname, v, f"'{v}' is not a 2-letter ISO country code."))
                clean[fname][i] = code

            elif spec.type == "enum":
                norm = lookup.get(" ".join(v.upper().replace("_", " ").split()))
                if norm is None:
                    rule = "invalid_transaction_type" if fname == "transaction_type" else "invalid_choice"
                    issues.append(_issue(rule, r, fname, v,
                                         f"'{v}' is not a valid {label}; expected one of {', '.join(spec.choices)}."))
                clean[fname][i] = norm or v

            elif spec.type == "state":
                code = v.upper().strip(". ")
                if is_us[i] and code not in US_STATES:
                    issues.append(_issue("invalid_state", r, fname, v,
                                         f"'{v}' is not a 2-letter USPS state code (e.g. CA, NY, TX)."))
                clean[fname][i] = code

            elif spec.type == "postal_code":
                zip_ = v.strip()
                if zip_.endswith(".0"):  # Excel turned it into a float
                    zip_ = zip_[:-2]
                if is_us[i] and not US_ZIP.match(zip_):
                    if zip_.isdigit() and len(zip_) == 4:  # e.g. 02134 (Boston) saved as a number
                        padded = zip_.zfill(5)
                        issues.append(_issue("postal_code_lost_leading_zero", r, fname, v,
                                             f"ZIP '{v}' has 4 digits; probably {padded} with its "
                                             f"leading zero dropped by Excel.", "leading_zero"))
                        zip_ = padded
                    else:
                        issues.append(_issue("invalid_postal_code", r, fname, v,
                                             f"'{v}' is not a 5-digit or ZIP+4 code."))
                clean[fname][i] = zip_

            elif spec.type == "industry":
                code = v.replace(" ", "")
                if code.isdigit() and not 2 <= len(code) <= 6:
                    issues.append(_issue("invalid_industry_code", r, fname, v,
                                         f"Industry code '{v}' has {len(code)} digits; NAICS codes have 2–6 and "
                                         f"SIC codes 4."))
                clean[fname][i] = v

            else:
                clean[fname][i] = v

            if allowed is not None and clean[fname][i] is not None and str(clean[fname][i]).upper() not in allowed:
                issues.append(_issue("not_allowed_value", r, fname, v,
                                     f"'{v}' is not on the allowed list for '{label}'."))

    # ---------------------------------------------------------------- pass 2: cross-field
    for i in range(n):
        r = sheet_row(i)
        c = {k: v[i] for k, v in clean.items()}
        inc, exp, txd = c["inception_date"], c["expiry_date"], c["transaction_date"]
        ttype = c["transaction_type"]

        if isinstance(inc, date) and isinstance(exp, date):
            if exp < inc:
                hint = None
                si, se = swap_day_month(inc), swap_day_month(exp)
                if (si and si <= exp) or (se and inc <= se) or (si and se and si <= se):
                    hint = "day_month_swapped"
                elif exp.year < inc.year:
                    hint = "dates_reversed"
                issues.append(_issue("expiry_before_inception", r, "expiry_date", f"{inc} → {exp}",
                                     f"Expiration {exp} is before effective date {inc}.", hint))
            elif (exp - inc).days > MAX_TERM_DAYS or (exp - inc).days == 0:
                issues.append(_issue("policy_term_out_of_range", r, "expiry_date", f"{(exp - inc).days} days",
                                     f"Policy term is {(exp - inc).days} days."))

        if isinstance(txd, date):
            if txd > today:
                issues.append(_issue("transaction_date_in_future", r, "transaction_date", str(txd),
                                     f"Transaction date {txd} is after today ({today})."))
            if isinstance(exp, date) and txd > exp:
                issues.append(_issue("transaction_date_after_expiry", r, "transaction_date", str(txd),
                                     f"Transaction date {txd} is after the expiration date {exp}."))

        nr = c["new_renewal"]
        if (ttype == "NB" and nr == "Renewal") or (ttype == "REN" and nr == "New"):
            issues.append(_issue("transaction_type_conflict", r, "transaction_type", f"{ttype} / {nr}",
                                 f"Transaction type {ttype} contradicts New / Renewal = {nr}."))

        for f in NON_NEGATIVE:
            if isinstance(c[f], float) and c[f] < 0:
                issues.append(_issue("negative_amount", r, f, str(c[f]),
                                     f"{FIELDS_BY_NAME[f].label} is negative ({c[f]:,.2f})."))

        share = c["share_pct"]
        if share is not None:
            if share <= 0 or share > 100:
                issues.append(_issue("share_pct_out_of_range", r, "share_pct", str(share),
                                     f"Share of {share}% must be above 0 and at most 100."))
            elif share <= 1 and share != 1:
                issues.append(Issue("share_pct_out_of_range", "warning", r, "share_pct", str(share),
                                    f"Share of {share}% is very small; it may be a fraction ({share * 100:g}%).",
                                    "fraction_not_percent"))

        layer, att = c["primary_excess"], c["attachment"]
        if layer == "Excess" and att is not None and att <= 0:
            issues.append(_issue("attachment_inconsistent", r, "attachment", str(att),
                                 "Excess policy with no attachment point."))
        elif layer == "Primary" and att is not None and att > 0:
            issues.append(Issue("attachment_inconsistent", "warning", r, "attachment", str(att),
                                f"Primary policy with an attachment of {att:,.0f}; check whether it is excess.",
                                "primary_with_attachment"))

        lim, ded = c["limit"], c["deductible"]
        if lim is not None and ded is not None and lim > 0 and ded > lim:
            issues.append(_issue("deductible_exceeds_limit", r, "deductible", str(ded),
                                 f"Deductible {ded:,.0f} is larger than the limit {lim:,.0f}."))

        gross = c["gross_premium"]
        if gross is not None and gross < 0 and ttype not in RETURN_TYPES:
            issues.append(_issue("negative_premium", r, "gross_premium", str(gross),
                                 f"Gross premium {gross} is negative on a '{ttype}' transaction."))

        pct = c["commission_pct"]
        if pct is not None and not (0 <= pct <= MAX_COMMISSION_PCT):
            issues.append(_issue("commission_pct_out_of_range", r, "commission_pct", str(pct),
                                 f"Commission of {pct}% is outside 0–{MAX_COMMISSION_PCT}%."))
        elif pct is not None and 0 < pct < 1:
            issues.append(_issue("commission_pct_out_of_range", r, "commission_pct", str(pct),
                                 f"Commission of {pct}% is suspiciously low.", "fraction_not_percent"))

        comm = c["commission_amount"]
        if gross is not None and pct is not None and comm is not None:
            expected = round(gross * pct / 100, 2)
            if abs(expected - comm) > max(MONEY_TOLERANCE, abs(expected) * 0.005):
                issues.append(_issue("commission_mismatch", r, "commission_amount", str(comm),
                                     f"Commission {comm} ≠ {pct}% of {gross} ({expected})."))

        net = c["net_premium"]
        if gross is not None and comm is not None and net is not None:
            expected = round(gross - comm, 2)
            if abs(expected - net) > MONEY_TOLERANCE:
                issues.append(_issue("net_premium_mismatch", r, "net_premium", str(net),
                                     f"Net premium {net} ≠ gross {gross} − commission {comm} ({expected})."))

        si = c["sum_insured"]
        if si is not None and gross is not None and si > 0 and gross > si:
            issues.append(_issue("premium_exceeds_sum_insured", r, "gross_premium", str(gross),
                                 f"Premium {gross} is larger than sum insured {si}."))

    # ---------------------------------------------------------------- pass 3: duplicates
    mapped_cols = [col for col in mapping.values() if col in df.columns]
    if mapped_cols:
        dup_mask = df.duplicated(subset=mapped_cols, keep="first")
        for i in df.index[dup_mask]:
            issues.append(_issue("duplicate_row", sheet_row(i), None, None,
                                 "This row is an exact copy of an earlier row."))
        key_fields = ["policy_number", "transaction_type", "inception_date"]
        if all(k in mapping for k in key_fields):
            seen = {}
            exact = set(df.index[dup_mask])
            for i in range(n):
                key = tuple(clean[k][i] for k in key_fields)
                if None in key or "" in key:
                    continue
                if key in seen and i not in exact:
                    issues.append(_issue("duplicate_policy", sheet_row(i), "policy_number", str(key[0]),
                                         f"Policy {key[0]} ({key[1]}, effective {key[2]}) also appears on row "
                                         f"{sheet_row(seen[key])}."))
                seen.setdefault(key, i)

    clean_df = pd.DataFrame(clean)
    row_severity: Dict[int, str] = {}
    for iss in issues:
        if iss.row is not None and row_severity.get(iss.row) != "error":
            row_severity[iss.row] = iss.severity
    clean_df.insert(0, "source_row", [sheet_row(i) for i in range(n)])
    clean_df["row_status"] = [row_severity.get(sheet_row(i), "ok") for i in range(n)]

    return {
        "clean": clean_df,
        "issues": [asdict(i) for i in issues],
        "stats": _stats(clean_df, issues, date_formats, mapping),
    }


def _stats(clean_df: pd.DataFrame, issues: List[Issue], date_formats: dict, mapping: dict) -> dict:
    totals = defaultdict(lambda: defaultdict(float))
    for _, row in clean_df.iterrows():
        ccy = row["currency"] or "UNKNOWN"
        for f in ("gross_premium", "commission_amount", "net_premium", "tax_amount"):
            if isinstance(row[f], (int, float)) and not pd.isna(row[f]):
                totals[ccy][f] += row[f]
    status_counts = clean_df["row_status"].value_counts().to_dict()

    # CDE completeness: share of rows where each required field holds a usable value.
    bad_cells = defaultdict(set)
    for i in issues:
        if i.row is not None and i.field and i.severity == "error":
            bad_cells[i.field].add(i.row)
    n = len(clean_df)
    completeness = {}
    for f in REQUIRED_FIELDS:
        if f not in mapping:
            completeness[f] = 0.0
        else:
            filled = sum(1 for v in clean_df[f] if v is not None and v != "" and not (isinstance(v, float) and pd.isna(v)))
            completeness[f] = round(max(0, filled - len(bad_cells[f])) / n, 3) if n else 1.0

    return {
        "rows": n,
        "rows_ok": int(status_counts.get("ok", 0)),
        "rows_with_warnings": int(status_counts.get("warning", 0)),
        "rows_with_errors": int(status_counts.get("error", 0)),
        "errors": sum(1 for i in issues if i.severity == "error"),
        "warnings": sum(1 for i in issues if i.severity == "warning"),
        "control_totals": {c: {k: round(v, 2) for k, v in t.items()} for c, t in totals.items()},
        "date_formats": date_formats,
        "cde_completeness": completeness,
    }


def group_issues(issues: List[dict], examples: int = 5) -> List[dict]:
    """Group issues by rule, field and diagnosis hint for the summary and the report."""
    groups: Dict[tuple, dict] = {}
    for iss in issues:
        key = (iss["rule"], iss["severity"], iss.get("field") if iss["rule"] in _PER_FIELD else None, iss.get("hint"))
        g = groups.setdefault(key, {
            "rule": iss["rule"], "hint": iss.get("hint"), "severity": iss["severity"],
            "field": key[2],
            "title": RULES[iss["rule"]][1] + (f": {FIELDS_BY_NAME[key[2]].label}" if key[2] in FIELDS_BY_NAME else ""),
            "count": 0, "rows": [], "examples": [],
        })
        g["count"] += 1
        if iss["row"] is not None:
            g["rows"].append(iss["row"])
        if len(g["examples"]) < examples:
            g["examples"].append({"row": iss["row"], "field": iss["field"], "value": iss["value"],
                                  "message": iss["message"]})
    order = {"error": 0, "warning": 1}
    return sorted(groups.values(), key=lambda g: (order[g["severity"]], -g["count"]))


# Rules whose groups are split by field, so "Missing: Limits" and "Missing: Deductible" are separate.
_PER_FIELD = {"missing_required", "placeholder_value", "invalid_date", "mixed_date_format", "invalid_number",
              "abbreviated_number", "invalid_choice", "not_allowed_value", "unmapped_required_field",
              "ambiguous_date_format", "negative_amount"}
