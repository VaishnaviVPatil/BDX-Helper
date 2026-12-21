"""Generate deliberately messy synthetic bordereaux with known answers.

Every file gets:
  - real-looking column names drawn from an alias pool (kept separate from the
    hints in app/schema.py, so the fuzzy baseline doesn't get the answers),
  - a random date format, value spellings, column order, casing and decoy columns,
  - injected data errors at recorded rows (and sometimes a missing CDE column).

Its answer key, <name>.truth.json, holds the correct mapping and the injected errors.
Synthetic data only: no client data is ever used.

    python scripts/generate_synthetic.py --files 20 --out eval/data --seed 7
"""

import argparse
import json
import random
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
from faker import Faker

ALIASES = {
    "policy_number": ["Policy No.", "POLICY_REF", "Pol Ref", "Certificate Ref", "Cert #", "PolicyID", "Risk Reference"],
    "insured_name": ["Insured", "Assured Name", "Insd Name", "Policyholder", "Named Insured", "Name of Insured"],
    "transaction_type": ["Trans Type", "Txn", "Transaction", "Entry Type", "Movement", "Endt Type"],
    "new_renewal": ["New/Ren", "NB/RN", "New or Renewal", "Policy Status (N/R)", "NEW_RENEWAL_IND"],
    "transaction_date": ["Trans Date", "Booked Date", "Processed On", "Entry Date", "Accounting Date", "Txn Dt"],
    "inception_date": ["Inception", "Incep Dt", "Eff Date", "Period From", "Policy Effective", "Risk Inception Date"],
    "expiry_date": ["Expiry", "Exp Dt", "Expiration", "Period To", "Policy Expiration", "Risk Expiry Date"],
    "coverage_type": ["Coverage", "Cov Type", "Line", "Product", "LOB", "Class of Business"],
    "claims_basis": ["CM/OCC", "Trigger", "Policy Form", "Claims Made / Occurrence", "Basis of Cover"],
    "primary_excess": ["P/X", "Layer", "Primary/XS", "Prim or Excess", "Position"],
    "limit": ["Limit", "Policy Limit", "Limit of Liability", "Each Occ Limit", "Occ Limit"],
    "attachment": ["Attach Pt", "Attachment Point", "Excess Of", "XS Point", "Underlying Limit"],
    "deductible": ["Ded", "SIR", "Retention", "Deductible/SIR", "Ded Amt"],
    "share_pct": ["Our Share", "Line %", "Written Line", "Participation %", "Share"],
    "industry": ["NAICS", "SIC Code", "Industry Desc", "Occupancy", "Trade"],
    "risk_basis": ["Exposure Basis", "Rating Basis", "Exp Base", "Rating Unit"],
    "risk_size": ["Exposure", "Exposure Amt", "Rating Exposure", "Exposure Value"],
    "risk_size_group": ["Size Band", "Exposure Band", "Size Cat", "Band"],
    "account_type": ["Acct Type", "Segment", "Account Segment", "Biz Segment", "Program Type"],
    "insured_address": ["Mailing Address", "Insd Addr", "Address 1", "Street Address", "Mail Addr"],
    "insured_state": ["State", "Insd State", "ST", "Mail State", "Risk State"],
    "insured_postal_code": ["Zip", "ZIP Code", "Postal", "Mail Zip", "Zip5"],
    "country": ["Risk Country", "Territory", "Ctry", "Location (ISO)", "Country Code"],
    "currency": ["Ccy", "Orig Ccy", "Currency", "Settlement Curr", "CUR"],
    "sum_insured": ["TSI", "TIV", "SI (Orig)", "Total Insured Value"],
    "gross_premium": ["Gross Premium", "GWP", "Gross Prem (Orig)", "Premium (100%)", "Written Prem"],
    "commission_pct": ["Comm %", "Brokerage %", "Commission Rate", "Acq Cost %"],
    "commission_amount": ["Comm Amt", "Brokerage", "Commission", "Acq Cost"],
    "net_premium": ["Net Prem", "Net Due UW", "Net to Carrier", "NWP", "Balance Due"],
    "tax_amount": ["SL Tax", "Tax", "Premium Tax", "Taxes & Fees", "Taxes"],
    "broker_name": ["Broker", "Producer", "Retail Agent", "Agent Name", "Wholesaler"],
}
DECOYS = {
    "UMR": lambda f: f"B{f.random_int(1000, 9999)}{f.bothify('??##').upper()}",
    "Binder Ref": lambda f: f"BDR-{f.random_int(100, 999)}",
    "Notes": lambda f: random.choice(["", "", "", "chase docs", "refer UW", "ok"]),
    "Row ID": None,  # filled with the row number
    "Bordereau Month": lambda f: random.choice(["2025-11", "2025-12"]),
    "Created By": lambda f: f.first_name(),
}
REQUIRED = ["policy_number", "insured_name", "transaction_type", "new_renewal", "transaction_date", "inception_date",
            "expiry_date", "coverage_type", "claims_basis", "primary_excess", "limit", "attachment", "deductible",
            "share_pct", "industry", "risk_basis", "risk_size", "risk_size_group", "account_type", "insured_address",
            "insured_state", "insured_postal_code", "currency", "gross_premium"]
OPTIONAL = ["country", "sum_insured", "commission_pct", "commission_amount", "net_premium", "tax_amount", "broker_name"]
DATE_FIELDS = ("transaction_date", "inception_date", "expiry_date")
MONEY_FIELDS = ("gross_premium", "commission_amount", "net_premium", "tax_amount", "sum_insured", "limit",
                "attachment", "deductible", "risk_size")

DATE_STYLES = ["%m/%d/%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y", "%m-%d-%Y"]
COVERAGES = ["General Liability", "Professional Liability", "Products Liability", "Excess Liability", "Cyber",
             "Directors & Officers", "Property"]
INDUSTRIES = [("238220", "Plumbing & HVAC Contractors"), ("541330", "Engineering Services"),
              ("722511", "Full-Service Restaurants"), ("531120", "Lessors of Nonresidential Buildings"),
              ("621111", "Offices of Physicians"), ("484121", "General Freight Trucking"),
              ("5812", "Eating Places (SIC)"), ("7372", "Prepackaged Software (SIC)")]
RISK_BASES = {"Revenue": (250_000, 80_000_000), "Payroll": (100_000, 20_000_000), "TIV": (500_000, 150_000_000),
              "Employees": (2, 900)}
ACCOUNT_TYPES = ["Commercial", "Small Business", "Middle Market", "Program"]
TRANS_STYLES = [
    {"NB": "NB", "REN": "REN", "MTA": "MTA", "CAN": "CAN", "REI": "REI", "EXT": "EXT"},
    {"NB": "New Business", "REN": "Renewal", "MTA": "Endorsement", "CAN": "Cancellation", "REI": "Reinstatement",
     "EXT": "Extension"},
    {"NB": "N", "REN": "R", "MTA": "END", "CAN": "CXL", "REI": "REINST", "EXT": "EXT"},
]
NR_STYLES = [{"New": "New", "Renewal": "Renewal"}, {"New": "N", "Renewal": "R"}, {"New": "NB", "Renewal": "REN"}]
CB_STYLES = [{"Claims Made": "Claims Made", "Occurrence": "Occurrence"}, {"Claims Made": "CM", "Occurrence": "OCC"},
             {"Claims Made": "Claims-Made", "Occurrence": "Occ"}]
PX_STYLES = [{"Primary": "Primary", "Excess": "Excess"}, {"Primary": "P", "Excess": "X"},
             {"Primary": "PRI", "Excess": "XS"}]
LIMITS = [1_000_000, 2_000_000, 3_000_000, 5_000_000, 10_000_000]
CA_PROVINCES = ["ON", "BC", "QC", "AB"]


def size_band(value: float, basis: str) -> str:
    if basis == "Employees":
        return "1-10" if value <= 10 else "11-50" if value <= 50 else "51-250" if value <= 250 else "250+"
    for cap, label in [(1e6, "0-1M"), (5e6, "1M-5M"), (25e6, "5M-25M"), (100e6, "25M-100M")]:
        if value <= cap:
            return label
    return "100M+"


def clean_row(fake: Faker, i: int, canada_share: float) -> dict:
    today = date.today()
    ttype = random.choices(["NB", "REN", "MTA", "CAN", "REI", "EXT"], weights=[45, 35, 10, 5, 3, 2])[0]
    new_renewal = {"NB": "New", "REN": "Renewal"}.get(ttype, random.choice(["New", "Renewal"]))
    inception = fake.date_between(start_date="-330d", end_date="+30d")
    expiry = inception + timedelta(days=365 if random.random() < 0.9 else random.choice([180, 90, 455]))
    if ttype in ("NB", "REN"):
        txd = inception - timedelta(days=random.randint(0, 25))
    else:
        txd = inception + timedelta(days=random.randint(1, max(1, (expiry - inception).days - 1)))
    txd = min(txd, today - timedelta(days=1))

    layer = "Excess" if random.random() < 0.25 else "Primary"
    limit = random.choice(LIMITS)
    attachment = random.choice(LIMITS) if layer == "Excess" else 0
    basis = random.choice(list(RISK_BASES))
    lo, hi = RISK_BASES[basis]
    risk_size = round(random.uniform(lo, hi), -3 if basis != "Employees" else 0)
    naics, desc = random.choice(INDUSTRIES)

    is_ca = random.random() < canada_share
    country = "CA" if is_ca else "US"
    gross = round(limit * random.uniform(0.0008, 0.012) * (0.4 if layer == "Excess" else 1), 2)
    if ttype in ("CAN", "MTA") and random.random() < 0.6:
        gross = -round(gross * random.uniform(0.1, 0.6), 2)
    pct = random.choice([10, 12.5, 15, 17.5, 20, 22.5, 25])
    comm = round(gross * pct / 100, 2)
    return {
        "policy_number": f"{random.choice(['ESL', 'MGA', 'PX'])}{fake.random_int(10000, 99999)}-{i % 7 + 1:02d}",
        "insured_name": fake.company() if random.random() < 0.85 else fake.name(),
        "transaction_type": ttype,
        "new_renewal": new_renewal,
        "transaction_date": txd,
        "inception_date": inception,
        "expiry_date": expiry,
        "coverage_type": random.choice(COVERAGES),
        "claims_basis": random.choice(["Claims Made", "Occurrence"]),
        "primary_excess": layer,
        "limit": float(limit),
        "attachment": float(attachment),
        "deductible": float(random.choice([0, 1000, 2500, 5000, 10000, 25000])),
        "share_pct": random.choice([100, 100, 100, 50, 25, 33.33, 10]),
        "industry": naics if random.random() < 0.7 else desc,
        "risk_basis": basis,
        "risk_size": risk_size,
        "risk_size_group": size_band(risk_size, basis),
        "account_type": random.choice(ACCOUNT_TYPES),
        "insured_address": fake.street_address(),
        "insured_state": random.choice(CA_PROVINCES) if is_ca else fake.state_abbr(include_territories=False),
        "insured_postal_code": fake.bothify("?#? #?#").upper() if is_ca else fake.zipcode(),
        "country": country,
        "currency": "CAD" if is_ca else "USD",
        "sum_insured": float(round(risk_size * 1.5, -3)) if basis == "TIV" else "",
        "gross_premium": gross,
        "commission_pct": pct,
        "commission_amount": comm,
        "net_premium": round(gross - comm, 2),
        "tax_amount": round(abs(gross) * random.choice([0.03, 0.035, 0.05]), 2) * (1 if gross >= 0 else -1),
        "broker_name": random.choice(["Amwins", "RT Specialty", "CRC", "Burns & Wilcox", "Brown & Riding"])
        + " " + fake.city(),
    }


def make_file(idx: int, fake: Faker, out: Path) -> None:
    n = random.randint(40, 160)
    optional = random.sample(OPTIONAL, k=random.randint(2, len(OPTIONAL)))
    fields = REQUIRED + optional
    canada_share = 0.15 if "country" in optional else 0.0  # without a country column every risk is US
    date_fmt = random.choice(DATE_STYLES)
    styles = {"transaction_type": random.choice(TRANS_STYLES), "new_renewal": random.choice(NR_STYLES),
              "claims_basis": random.choice(CB_STYLES), "primary_excess": random.choice(PX_STYLES)}
    rows = [clean_row(fake, i, canada_share) for i in range(n)]
    injected = []
    raw_overrides = {}  # (row index, field) -> literal text written to the file

    def pick(k, where=lambda r: True, cell=None):
        """Random rows matching `where`; with `cell`, only rows whose cell has no override yet."""
        pool = [i for i in range(n) if where(rows[i]) and (cell is None or (i, cell) not in raw_overrides)]
        return random.sample(pool, k=min(k, len(pool)))

    def add(rule, i, **extra):
        injected.append({"rule": rule, "row": i + 2, **extra})

    # --- the original premium errors
    for i in pick(random.randint(2, 6)):
        # Expiration keyed month-first in a day-first file (or vice versa): a short-term policy
        # from 15 May to 3 Oct shows expiry "10/03", which reads as 10 March.
        r = rows[i]
        y = r["inception_date"].year
        m, d = random.randint(3, 6), random.randint(13, 28)
        m2, d2 = random.randint(m + 2, 12), random.randint(1, m - 1)
        r["inception_date"] = date(y, m, d)
        r["expiry_date"] = date(y, d2, m2)  # as the parser will read it
        r["transaction_date"] = min(r["transaction_date"], r["expiry_date"])
        add("expiry_before_inception", i, hint="day_month_swapped")
    for i in pick(random.randint(1, 3)):
        rows[i]["currency"] = random.choice(["US$", "USDD", "Dollars", "CDN"])
        add("invalid_currency", i)
    if {"commission_amount", "net_premium"} <= set(fields):
        for i in pick(random.randint(1, 3)):
            rows[i]["net_premium"] = round(rows[i]["net_premium"] + random.choice([10, 100, 250.5]), 2)
            add("net_premium_mismatch", i)
    for i in pick(random.randint(0, 2), lambda r: r["transaction_type"] in ("NB", "REN") and r["gross_premium"] > 0):
        r = rows[i]
        for k in ("gross_premium", "commission_amount", "net_premium", "tax_amount"):
            r[k] = -r[k]
        add("negative_premium", i)
    for i in pick(random.randint(1, 2)):
        f = random.choice(["policy_number", "insured_name", "gross_premium"])
        rows[i][f] = ""
        add("missing_required", i, field=f)

    # --- CDE errors
    for i in pick(random.randint(1, 3)):
        f = random.choice(["limit", "deductible", "industry", "risk_basis", "account_type", "insured_address"])
        raw_overrides[(i, f)] = random.choice(["TBC", "N/A", "TBA", "-"])
        add("placeholder_value", i, field=f)
    for i in pick(random.randint(1, 3), cell="transaction_date"):
        other = "%d-%b-%Y" if date_fmt == "%Y-%m-%d" else "%Y-%m-%d"
        raw_overrides[(i, "transaction_date")] = rows[i]["transaction_date"].strftime(other)
        add("mixed_date_format", i)
    for i in pick(random.randint(1, 2), lambda r: r["country"] == "US", cell="insured_state"):
        raw_overrides[(i, "insured_state")] = random.choice(["Calif", "XX", "Texas", "N.Y"])
        add("invalid_state", i)
    for i in pick(random.randint(1, 2), lambda r: r["country"] == "US", cell="insured_postal_code"):
        raw_overrides[(i, "insured_postal_code")] = str(random.randint(1000, 9999))
        add("postal_code_lost_leading_zero", i)
    for i in pick(random.randint(0, 2), lambda r: r["country"] == "US", cell="insured_postal_code"):
        raw_overrides[(i, "insured_postal_code")] = random.choice(["ABCDE", "123", "9021O"])
        add("invalid_postal_code", i)
    for i in pick(random.randint(1, 2), lambda r: r["share_pct"] != 100):
        rows[i]["share_pct"] = rows[i]["share_pct"] / 100
        add("share_pct_out_of_range", i)
    for i in pick(random.randint(1, 2), lambda r: r["transaction_type"] == "NB"):
        rows[i]["new_renewal"] = "Renewal"
        add("transaction_type_conflict", i)
    for i in pick(random.randint(1, 2), lambda r: r["primary_excess"] == "Excess"):
        rows[i]["attachment"] = 0.0
        add("attachment_inconsistent", i)
    for i in pick(random.randint(0, 2), cell="limit"):
        raw_overrides[(i, "limit")] = f"{int(rows[i]['limit'] / 1e6)}M"
        add("abbreviated_number", i)
    for i in pick(random.randint(0, 1), cell="transaction_date"):
        rows[i]["transaction_date"] = date.today() + timedelta(days=random.randint(400, 700))
        add("transaction_date_in_future", i)
    for i in pick(random.randint(0, 1), cell="claims_basis"):
        raw_overrides[(i, "claims_basis")] = random.choice(["Both", "CMO", "Claims"])
        add("invalid_choice", i, field="claims_basis")

    # Sometimes a CDE column is missing from the file altogether.
    if random.random() < 0.15:
        dropped = random.choice(["risk_size_group", "account_type", "transaction_date", "share_pct", "deductible"])
        fields = [f for f in fields if f != dropped]
        injected = [e for e in injected if e.get("field") != dropped and not
                    (dropped == "transaction_date" and e["rule"] in ("mixed_date_format", "transaction_date_in_future"))
                    and not (dropped == "share_pct" and e["rule"] == "share_pct_out_of_range")]
        injected.append({"rule": "unmapped_required_field", "row": None, "field": dropped})

    # --- render with this MGA's quirks
    aliases = {f: random.choice(ALIASES[f]) for f in fields}
    if random.random() < 0.3:
        aliases = {f: a.upper() for f, a in aliases.items()}
    decoys = random.sample(list(DECOYS), k=random.randint(1, 3))

    def fmt(i, f, v):
        if (i, f) in raw_overrides:
            return raw_overrides[(i, f)]
        if v == "" or v is None:
            return ""
        if f in DATE_FIELDS:
            return v.strftime(date_fmt)
        if f in styles:
            return styles[f][v]
        if f in MONEY_FIELDS and isinstance(v, float):
            return f"{v:,.2f}" if random.random() < 0.5 else f"{v:.2f}"
        return v

    records = []
    for i, r in enumerate(rows):
        rec = {aliases[f]: fmt(i, f, r[f]) for f in fields}
        for d in decoys:
            rec[d] = i + 1 if DECOYS[d] is None else DECOYS[d](fake)
        records.append(rec)

    for i in random.sample(range(n), k=random.randint(1, 3)):  # exact duplicates appended at the end
        records.append(dict(records[i]))
        injected.append({"rule": "duplicate_row", "row": len(records) + 1})

    df = pd.DataFrame(records)
    df = df[random.sample(list(df.columns), k=len(df.columns))]

    name = f"bdx_{idx:02d}"
    if random.random() < 0.3:
        path = out / f"{name}.xlsx"
        df.to_excel(path, index=False)
    else:
        path = out / f"{name}.csv"
        df.to_csv(path, index=False)
    truth = {
        "file": path.name,
        "date_format": date_fmt,
        "mapping": {aliases[f]: f for f in fields} | {d: None for d in decoys},
        "injected_errors": injected,
    }
    (out / f"{name}.truth.json").write_text(json.dumps(truth, indent=2))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", type=int, default=20)
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "eval" / "data"))
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    random.seed(args.seed)
    fake = Faker("en_US")
    Faker.seed(args.seed)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("bdx_*"):
        old.unlink()
    for i in range(1, args.files + 1):
        make_file(i, fake, out)
    print(f"Wrote {args.files} files and answer keys to {out}")


if __name__ == "__main__":
    main()
