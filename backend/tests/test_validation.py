from datetime import date

import pandas as pd

from app.parsing import detect_date_format, parse_abbreviated, parse_number
from app.schema import REQUIRED_FIELDS
from app.validation import group_issues, validate

TODAY = date(2025, 12, 1)

# One clean row, keyed by standard field. Source columns are named "src_<field>".
GOOD = {
    "policy_number": "P1", "insured_name": "Acme LLC", "transaction_type": "New Business", "new_renewal": "N",
    "transaction_date": "01/20/2025", "inception_date": "02/01/2025", "expiry_date": "02/01/2026",
    "coverage_type": "General Liability", "claims_basis": "OCC", "primary_excess": "P",
    "limit": "1,000,000", "attachment": "0", "deductible": "2,500", "share_pct": "100",
    "industry": "238220", "risk_basis": "Revenue", "risk_size": "4,500,000", "risk_size_group": "1M-5M",
    "account_type": "Commercial", "insured_address": "12 Main St", "insured_state": "MA",
    "insured_postal_code": "02134", "currency": "USD", "gross_premium": "1,000.00", "commission_pct": "20",
    "commission_amount": "200", "net_premium": "800",
}
MAPPING = {f: f"src_{f}" for f in GOOD}


def frame(*rows):
    return pd.DataFrame([{f"src_{k}": v for k, v in r.items()} for r in rows], dtype=str)


def row(**changes):
    return {**GOOD, **changes}


def run(*rows, mapping=MAPPING):
    return validate(frame(*rows), mapping, today=TODAY)


def found(result):
    return {(i["rule"], i["row"]) for i in result["issues"]}


def test_every_cde_is_required():
    for f in ["limit", "share_pct", "attachment", "deductible", "industry", "risk_basis", "risk_size",
              "claims_basis", "primary_excess", "account_type", "new_renewal", "coverage_type", "inception_date",
              "expiry_date", "transaction_date", "risk_size_group", "insured_address", "insured_state",
              "insured_postal_code"]:
        assert f in REQUIRED_FIELDS


def test_clean_row_passes():
    result = run(GOOD)
    assert result["issues"] == []
    assert result["stats"]["rows_ok"] == 1
    assert result["stats"]["control_totals"]["USD"]["net_premium"] == 800
    assert result["stats"]["cde_completeness"]["limit"] == 1.0


def test_unmapped_cde():
    mapping = {k: v for k, v in MAPPING.items() if k != "risk_size_group"}
    result = run(GOOD, mapping=mapping)
    assert ("unmapped_required_field", None) in found(result)
    assert result["stats"]["cde_completeness"]["risk_size_group"] == 0.0


def test_missing_and_placeholder_values():
    result = run(GOOD, row(policy_number="P2", deductible=""), row(policy_number="P3", industry="TBC"))
    assert ("missing_required", 3) in found(result)
    assert ("placeholder_value", 4) in found(result)


def test_transaction_types_and_conflicts():
    result = run(row(transaction_type="Reinstatement", new_renewal="Renewal"),
                 row(policy_number="P2", transaction_type="Swap"),
                 row(policy_number="P3", transaction_type="NB", new_renewal="Renewal"),
                 row(policy_number="P4", transaction_type="RENEWAL", new_renewal="NEW"))
    assert result["clean"]["transaction_type"][0] == "REI"
    assert ("invalid_transaction_type", 3) in found(result)
    assert ("transaction_type_conflict", 4) in found(result)
    assert ("transaction_type_conflict", 5) in found(result)


def test_enum_spellings():
    result = run(row(claims_basis="Claims-Made", primary_excess="XS", attachment="1M"),
                 row(policy_number="P2", claims_basis="Both"))
    assert result["clean"]["claims_basis"][0] == "Claims Made"
    assert result["clean"]["primary_excess"][0] == "Excess"
    assert ("invalid_choice", 3) in found(result)


def test_date_formats():
    result = run(GOOD, row(policy_number="P2", transaction_date="2025-01-20"),
                 row(policy_number="P3", transaction_date="31/31/2025"),
                 row(policy_number="P4", transaction_date="01/20/2027"))
    assert ("mixed_date_format", 3) in found(result)
    assert result["clean"]["transaction_date"][1] == date(2025, 1, 20)
    assert ("invalid_date", 4) in found(result)
    assert ("transaction_date_in_future", 5) in found(result)
    assert ("transaction_date_after_expiry", 5) in found(result)


def test_ambiguous_date_column():
    rows = [row(policy_number=f"P{i}", transaction_date="01/05/2025", inception_date="02/03/2025",
                expiry_date="02/03/2026") for i in range(3)]
    result = run(*rows)
    assert any(i["rule"] == "ambiguous_date_format" for i in result["issues"])


def test_day_month_swap_is_diagnosed():
    # Day-first file: meant 3 October, keyed month-first, so it reads as 10 March.
    day_first = dict(GOOD, transaction_date="20/01/2025", inception_date="15/05/2025", expiry_date="10/03/2025")
    result = run(dict(GOOD, transaction_date="20/01/2025", inception_date="15/02/2025", expiry_date="15/02/2026"),
                 dict(day_first, policy_number="P2"))
    issue = next(i for i in result["issues"] if i["rule"] == "expiry_before_inception")
    assert issue["row"] == 3 and issue["hint"] == "day_month_swapped"


def test_address_rules():
    result = run(row(insured_state="Calif"), row(policy_number="P2", insured_postal_code="2134"),
                 row(policy_number="P3", insured_postal_code="ABCDE"),
                 row(policy_number="P4", insured_postal_code="12345-6789", insured_state="ny"))
    assert ("invalid_state", 2) in found(result)
    assert ("postal_code_lost_leading_zero", 3) in found(result)
    assert result["clean"]["insured_postal_code"][1] == "02134"
    assert ("invalid_postal_code", 4) in found(result)
    assert not {r for r, n in found(result) if n == 5}


def test_non_us_address_skips_us_checks():
    mapping = {**MAPPING, "country": "src_country"}
    result = run(row(country="CA", insured_state="ON", insured_postal_code="M5V 2T6", currency="CAD"), mapping=mapping)
    assert result["issues"] == []


def test_layer_limits_and_share():
    result = run(row(primary_excess="Excess", attachment="0"),
                 row(policy_number="P2", attachment="1,000,000"),
                 row(policy_number="P3", share_pct="0.25"),
                 row(policy_number="P4", share_pct="120"),
                 row(policy_number="P5", deductible="2,000,000"),
                 row(policy_number="P6", limit="-1000000"),
                 row(policy_number="P7", limit="5MM"))
    f = found(result)
    assert ("attachment_inconsistent", 2) in f
    assert ("attachment_inconsistent", 3) in f  # primary with an attachment (warning)
    assert ("share_pct_out_of_range", 4) in f and ("share_pct_out_of_range", 5) in f
    assert ("deductible_exceeds_limit", 6) in f
    assert ("negative_amount", 7) in f
    assert ("abbreviated_number", 8) in f
    assert result["clean"]["limit"][6] == 5_000_000


def test_industry_codes():
    result = run(row(industry="Restaurants"), row(policy_number="P2", industry="1234567"))
    assert ("invalid_industry_code", 3) in found(result)
    assert ("invalid_industry_code", 2) not in found(result)


def test_money_and_codes():
    bad = row(transaction_type="Renewal", new_renewal="Renewal", currency="UKP", gross_premium="(500.00)",
              commission_pct="0.2", commission_amount="100", net_premium="450")
    rules = {r for r, _ in found(run(bad))}
    assert {"invalid_currency", "negative_premium", "commission_pct_out_of_range",
            "commission_mismatch", "net_premium_mismatch"} <= rules


def test_duplicates():
    result = run(GOOD, GOOD)
    assert ("duplicate_row", 3) in found(result)


def test_grouping_splits_by_field():
    result = run(row(deductible="", limit=""), row(policy_number="P2", deductible=""))
    titles = {g["title"]: g["count"] for g in group_issues(result["issues"])}
    assert titles["Missing required value: Deductible"] == 2
    assert titles["Missing required value: Limits"] == 1


def test_parsers():
    assert parse_number("(1,234.50)") == (-1234.5, True)
    assert parse_number("$2,000") == (2000.0, True)
    assert parse_number("12.5%") == (12.5, True)
    assert parse_number("abc") == (None, False)
    assert parse_abbreviated("2.5MM") == 2_500_000
    assert parse_abbreviated("$500K") == 500_000
    assert detect_date_format(["31/01/2025", "01/02/2025"]) == "%d/%m/%Y"
    assert detect_date_format(["2025-01-31"]) == "%Y-%m-%d"
