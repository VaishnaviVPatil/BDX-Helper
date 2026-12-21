"""Built-in, rule-based explanations of validation issues: no AI, no credits.

Each issue group gets a plain-English explanation built from its count, the
diagnosis hint computed by the rules engine and an example, plus a standard fix.
"""

from typing import List

FIXES = {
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

HINT_TEXT = {
    "day_month_swapped": "The day and month look swapped: swapping them back gives a valid policy period.",
    "dates_reversed": "The effective and expiration dates look reversed.",
    "fraction_not_percent": "The value looks like a fraction (0.25) rather than a percentage (25).",
    "leading_zero": "Excel probably stored the ZIP as a number and dropped its leading zero.",
    "primary_with_attachment": "Primary policies normally attach at 0.",
    "confirm_date_format": "Dates like 03/04 can't be told apart without the MGA's format.",
}


def _rows_phrase(g: dict) -> str:
    n = g["count"]
    if g["rule"] == "unmapped_required_field" or not g["rows"]:
        return f"{n} issue{'s' if n != 1 else ''}"
    return f"{n} row{'s' if n != 1 else ''}"


def explain_group(g: dict) -> dict:
    text = f"{_rows_phrase(g)}: {g['title'][0].lower()}{g['title'][1:]}."
    if g.get("hint") in HINT_TEXT:
        text += " " + HINT_TEXT[g["hint"]]
    ex = next((e for e in g["examples"] if e.get("message")), None)
    if ex:
        where = f"Row {ex['row']}: " if ex.get("row") else ""
        text += f" Example: {where}{ex['message']}"
    return {"explanation": text, "suggested_fix": FIXES.get(g["rule"], "Review the listed rows.")}


def rules_summary(groups: List[dict], stats: dict) -> dict:
    overview = (f"{stats['rows']} rows checked: {stats['rows_ok']} clean, {stats['rows_with_warnings']} with "
                f"warnings only, {stats['rows_with_errors']} with errors.")
    errors = [g for g in groups if g["severity"] == "error"]
    if errors:
        top = ", ".join(f"{g['title'].lower()} ({g['count']})" for g in errors[:3])
        overview += f" Fix first: {top}."
    elif not groups:
        overview += " Every check passed."
    else:
        overview += " No errors; review the warnings before loading."
    return {"overview": overview,
            "groups": [{"group_id": i, **explain_group(g)} for i, g in enumerate(groups)]}
