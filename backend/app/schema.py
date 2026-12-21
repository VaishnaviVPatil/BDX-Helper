"""The standard bordereau schema that every source file is mapped onto.

Fields marked cde=True are Critical Data Elements: required, and checked for
format in the raw file. To restrict a free-text CDE to your own codes, fill in
its `allowed` list; while it is None, only the format is checked.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    # "string" | "date" | "number" | "percent" | "currency" | "country" | "enum"
    # | "state" | "postal_code" | "industry"
    type: str
    required: bool
    description: str
    cde: bool = False
    # For enums: canonical value -> accepted spellings (matched case-insensitively).
    choices: Optional[Dict[str, List[str]]] = None
    # For free-text CDEs: your own list of allowed values. None = format check only.
    allowed: Optional[List[str]] = None
    # A few common spellings, used only by the offline fallback mapper.
    hints: List[str] = field(default_factory=list)

    @property
    def enum(self) -> Optional[List[str]]:
        return list(self.choices) if self.choices else None


TRANSACTION_TYPES = {
    "NB": ["NB", "N", "NEW", "NEW BUSINESS", "NEW POLICY"],
    "REN": ["REN", "R", "RN", "RENEWAL", "RENEWED"],
    "MTA": ["MTA", "END", "ENDT", "ENDORSEMENT", "ADJUSTMENT", "MID TERM ADJUSTMENT", "AP", "RP",
            "ADDITIONAL PREMIUM", "RETURN PREMIUM", "CHANGE"],
    "CAN": ["CAN", "CANX", "CXL", "CANC", "CANCEL", "CANCELLATION", "CANCELLED", "FLAT CANCEL"],
    "REI": ["REI", "REINST", "REINSTATEMENT", "REINSTATED"],
    "EXT": ["EXT", "EXTENSION", "EXTENDED"],
}

STANDARD_SCHEMA: List[Field] = [
    # --- policy identity
    Field("policy_number", "Policy Number", "string", True, "Unique policy or certificate reference issued by the MGA.",
          hints=["policy no", "policy ref", "certificate number", "cert no"]),
    Field("insured_name", "Insured Name", "string", True, "Name of the insured person or business.",
          hints=["insured", "policyholder", "client name", "assured"]),
    Field("transaction_type", "Transaction Type", "enum", True,
          "Type of transaction: NB new business, REN renewal, MTA endorsement/mid-term adjustment (additional or "
          "return premium), CAN cancellation, REI reinstatement, EXT extension.",
          cde=True, choices=TRANSACTION_TYPES, hints=["trans type", "transaction", "txn type"]),
    Field("new_renewal", "New / Renewal", "enum", True,
          "Whether the underlying policy is new business or a renewal of an existing policy.",
          cde=True, choices={"New": ["NEW", "N", "NB", "NEW BUSINESS"], "Renewal": ["RENEWAL", "R", "REN", "RENEW"]},
          hints=["new renewal", "new/renewal", "new or renewal", "nb ren"]),
    Field("transaction_date", "Transaction Date", "date", True,
          "Date the transaction was processed or booked by the MGA (not the cover start date).",
          cde=True, hints=["transaction date", "booked date", "processed date", "entry date"]),
    Field("inception_date", "Effective Date", "date", True, "Effective date: the date cover starts.",
          cde=True, hints=["effective date", "inception", "start date", "period from"]),
    Field("expiry_date", "Expiration Date", "date", True, "Expiration date: the date cover ends.",
          cde=True, hints=["expiration date", "expiry", "end date", "period to"]),

    # --- coverage
    Field("coverage_type", "Coverage Type", "string", True,
          "Coverage or line written, e.g. General Liability, Professional Liability, Property, Cyber.",
          cde=True, hints=["coverage", "coverage type", "line of business", "lob", "class"]),
    Field("claims_basis", "Claims Basis", "enum", True, "Claims-made or occurrence trigger.",
          cde=True, choices={"Claims Made": ["CLAIMS MADE", "CLAIMS-MADE", "CM", "C/M", "CLAIMS MADE AND REPORTED",
                                             "CMR"],
                             "Occurrence": ["OCCURRENCE", "OCC", "OCCURENCE", "O", "LOSSES OCCURRING", "LOD"]},
          hints=["claims basis", "trigger", "cm occ"]),
    Field("primary_excess", "Primary Excess Indicator", "enum", True,
          "Whether the policy is primary or sits in excess of underlying cover.",
          cde=True, choices={"Primary": ["PRIMARY", "P", "PRI", "PRIM"],
                             "Excess": ["EXCESS", "X", "XS", "EXC", "XOL", "UMBRELLA", "UMB"]},
          hints=["primary excess", "primary/excess", "layer", "p x indicator"]),
    Field("limit", "Limits", "number", True, "Policy limit of liability, in policy currency.",
          cde=True, hints=["limit", "limits", "policy limit", "limit of liability"]),
    Field("attachment", "Attachment", "number", True,
          "Attachment point in policy currency: 0 for primary policies, the underlying limit for excess.",
          cde=True, hints=["attachment", "attachment point", "excess of", "xs"]),
    Field("deductible", "Deductible", "number", True, "Deductible or self-insured retention amount.",
          cde=True, hints=["deductible", "ded", "sir", "retention", "excess amount"]),
    Field("share_pct", "Share %", "percent", True,
          "The carrier's share of the risk as a percentage, above 0 and up to 100.",
          cde=True, hints=["share", "share %", "line %", "participation", "our share"]),

    # --- risk
    Field("industry", "Industry", "industry", True,
          "Insured's industry: a NAICS or SIC code, or a description.",
          cde=True, hints=["industry", "naics", "sic", "occupancy", "trade"]),
    Field("risk_basis", "Risk Basis", "string", True,
          "The exposure base the risk is rated on, e.g. Revenue, Payroll, TIV, Employees, Units.",
          cde=True, hints=["risk basis", "exposure basis", "rating basis", "exposure base"]),
    Field("risk_size", "Risk Size", "number", True,
          "Size of the risk measured on the risk basis, e.g. annual revenue, payroll or TIV.",
          cde=True, hints=["risk size", "exposure", "exposure amount", "revenue", "turnover"]),
    Field("risk_size_group", "Risk Size Group", "string", True,
          "Band the risk size falls in, e.g. '0-1M', '1M-5M', 'Small', 'Mid-Market'.",
          cde=True, hints=["risk size group", "size band", "size group", "exposure band"]),
    Field("account_type", "Account Type", "string", True,
          "Type of account, e.g. Commercial, Personal, Program, Small Business.",
          cde=True, hints=["account type", "account", "segment", "business type"]),

    # --- insured location
    Field("insured_address", "Insured Mail Address", "string", True, "Insured's mailing street address.",
          cde=True, hints=["mail address", "mailing address", "address", "street"]),
    Field("insured_state", "Insured State", "state", True,
          "Insured's state or province; a 2-letter USPS code for US risks.",
          cde=True, hints=["state", "insured state", "province", "st"]),
    Field("insured_postal_code", "Insured Postal Code", "postal_code", True,
          "Insured's postal code; a 5-digit or ZIP+4 code for US risks.",
          cde=True, hints=["zip", "zip code", "postal code", "postcode"]),
    Field("country", "Country", "country", False, "ISO 3166-1 alpha-2 country code of the risk. Assumed US if absent.",
          hints=["risk country", "territory", "location country"]),

    # --- money
    Field("currency", "Currency", "currency", True, "ISO 4217 code of the premium currency, e.g. USD, GBP, EUR.",
          hints=["ccy", "premium currency", "settlement currency"]),
    Field("sum_insured", "Sum Insured", "number", False, "Total sum insured or total insured value (property).",
          hints=["si", "tsi", "tiv", "total sum insured"]),
    Field("gross_premium", "Gross Premium", "number", True,
          "Gross written premium before commission, excluding tax.", hints=["gwp", "gross premium", "premium"]),
    Field("commission_pct", "Commission %", "percent", False,
          "Broker/MGA commission as a percentage of gross premium (0-100).",
          hints=["commission %", "comm rate", "brokerage %"]),
    Field("commission_amount", "Commission", "number", False, "Commission amount in premium currency.",
          hints=["commission", "comm amount", "brokerage"]),
    Field("net_premium", "Net Premium", "number", False, "Premium due to the carrier: gross premium minus commission.",
          hints=["net premium", "net due", "npw"]),
    Field("tax_amount", "Tax", "number", False, "Premium taxes and surplus lines tax/fees.",
          hints=["ipt", "tax", "premium tax", "sl tax"]),
    Field("broker_name", "Broker", "string", False, "Name of the placing or retail broker / producer.",
          hints=["broker", "producer", "agent"]),
]

FIELDS_BY_NAME = {f.name: f for f in STANDARD_SCHEMA}
REQUIRED_FIELDS = [f.name for f in STANDARD_SCHEMA if f.required]
CDE_FIELDS = [f.name for f in STANDARD_SCHEMA if f.cde]

# ISO 4217 codes that bordereaux realistically carry. Extend as needed.
ISO_CURRENCIES = {
    "AED", "AUD", "BRL", "CAD", "CHF", "CNY", "CZK", "DKK", "EUR", "GBP", "HKD", "INR",
    "JPY", "KRW", "MXN", "NOK", "NZD", "PLN", "SEK", "SGD", "USD", "ZAR",
}

# USPS codes: 50 states, DC, territories, Freely Associated States (FM, MH, PW)
# and military mail (AA, AE, AP), since this is a mailing address.
US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA",
    "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK",
    "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC", "PR", "GU", "VI",
    "AS", "MP", "FM", "MH", "PW", "AA", "AE", "AP",
}
