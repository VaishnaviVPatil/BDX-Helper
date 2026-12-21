import pandas as pd

from app.rules_mapper import rule_map_columns


def mapped(df):
    return {m["source_column"]: (m["target_field"], m["confidence"]) for m in rule_map_columns(df)}


def test_headers_and_values_together():
    df = pd.DataFrame({
        "Policy No.": ["A1", "A2", "A3"],
        "Form Type": ["CM", "OCC", "CM"],          # header says nothing; values say Claims Basis
        "P/X": ["P", "X", "P"],
        "Eff Date": ["01/02/2025", "03/04/2025", "05/06/2025"],
        "Limit": ["1,000,000", "2M", "5,000,000"],
        "Zip": ["02134", "10001", "94105"],
        "Notes": ["chase", "", "ok"],
    }, dtype=str)
    m = mapped(df)
    assert m["Policy No."][0] == "policy_number"
    assert m["Form Type"][0] == "claims_basis" and m["Form Type"][1] < 0.8  # value-only match goes to review
    assert m["P/X"][0] == "primary_excess"
    assert m["Limit"][0] == "limit" and m["Limit"][1] >= 0.8
    assert m["Zip"][0] == "insured_postal_code"
    assert m["Notes"][0] is None


def test_wrong_type_is_not_mapped_by_name_alone():
    # Called "Limit" but full of dates: values veto the header.
    df = pd.DataFrame({"Limit": ["01/02/2025", "03/04/2025"]}, dtype=str)
    assert mapped(df)["Limit"][0] != "limit"
