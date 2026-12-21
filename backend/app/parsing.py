"""Reading uploaded files and parsing messy cell values."""

import io
import re
from datetime import date, datetime
from typing import List, Optional, Tuple

import pandas as pd

DATE_FORMATS = [
    "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%m-%d-%Y", "%d.%m.%Y",
    "%Y/%m/%d", "%d %b %Y", "%d-%b-%Y", "%d-%b-%y", "%b %d, %Y", "%d/%m/%y", "%m/%d/%y", "%Y%m%d",
]


def read_table(filename: str, content: bytes) -> pd.DataFrame:
    """Load a CSV or Excel file with every cell as a string, so nothing is silently coerced."""
    name = filename.lower()
    if name.endswith((".xlsx", ".xlsm", ".xls")):
        df = pd.read_excel(io.BytesIO(content), dtype=str, keep_default_na=False)
    elif name.endswith((".csv", ".txt")):
        text = None
        for encoding in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                text = content.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        df = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False, sep=None, engine="python")
    else:
        raise ValueError("Unsupported file type. Upload a .csv or .xlsx file.")

    df.columns = [str(c).strip() for c in df.columns]
    df = df.loc[:, [c for c in df.columns if c and not c.startswith("Unnamed:")]]
    df = df.apply(lambda col: col.map(lambda v: str(v).strip()))
    # Drop fully empty rows (common at the bottom of spreadsheets).
    df = df[~(df == "").all(axis=1)].reset_index(drop=True)
    return df


def _try_format(value: str, fmt: str) -> Optional[date]:
    try:
        return datetime.strptime(value, fmt).date()
    except ValueError:
        return None


def detect_date_format(values: List[str]) -> Optional[str]:
    """Pick the format that parses the most non-empty values in a column.

    Ties between day-first and month-first are broken toward day-first, the
    London market convention; the tie itself is reported as ambiguity by the caller.
    """
    sample = [v for v in values if v][:500]
    if not sample:
        return None
    best, best_hits = None, 0
    for fmt in DATE_FORMATS:
        hits = sum(1 for v in sample if _try_format(v, fmt) is not None)
        if hits > best_hits:
            best, best_hits = fmt, hits
    return best


def parse_date(value: str, fmt: Optional[str]) -> Optional[date]:
    if not value:
        return None
    if fmt:
        parsed = _try_format(value, fmt)
        if parsed:
            return parsed
    # Excel serial numbers that leaked through as text
    if re.fullmatch(r"\d{5}(\.0+)?", value):
        serial = int(float(value))
        if 20000 < serial < 80000:
            return (pd.Timestamp("1899-12-30") + pd.Timedelta(days=serial)).date()
    # Excel sometimes exports "2024-01-31 00:00:00"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]00:00:00", value):
        return _try_format(value[:10], "%Y-%m-%d")
    return None


def swap_day_month(d: date) -> Optional[date]:
    if d.day > 12:
        return None
    try:
        return date(d.year, d.day, d.month)
    except ValueError:
        return None


_NUM_CLEAN = re.compile(r"[,\s£$€]|GBP|USD|EUR", re.IGNORECASE)


def parse_number(value: str) -> Tuple[Optional[float], bool]:
    """Return (number, ok). Handles thousands separators, currency symbols,
    trailing %, and accounting negatives like (1,234.00)."""
    if value == "":
        return None, True
    v = value.strip()
    negative = v.startswith("(") and v.endswith(")")
    if negative:
        v = v[1:-1]
    v = _NUM_CLEAN.sub("", v).rstrip("%")
    if v.endswith("-"):  # SAP-style trailing minus
        negative, v = True, v[:-1]
    try:
        n = float(v)
    except ValueError:
        return None, False
    return (-n if negative else n), True


def parse_date_any(value: str, exclude: Optional[str] = None) -> Tuple[Optional[date], Optional[str]]:
    """Try every known format except the column's own. Returns (date, format) or (None, None)."""
    for fmt in DATE_FORMATS:
        if fmt != exclude:
            parsed = _try_format(value, fmt)
            if parsed:
                return parsed, fmt
    return None, None


_DAY_MONTH_PAIRS = [("%d/%m/%Y", "%m/%d/%Y"), ("%d-%m-%Y", "%m-%d-%Y"), ("%d/%m/%y", "%m/%d/%y")]


def is_ambiguous_day_month(values: List[str], fmt: Optional[str]) -> bool:
    """True when every value reads equally well day-first and month-first, so the
    column alone can't tell 03/04 (3 April) from 03/04 (4 March)."""
    sample = [v for v in values if v]
    for a, b in _DAY_MONTH_PAIRS:
        if fmt in (a, b) and sample:
            return all(_try_format(v, a) and _try_format(v, b) for v in sample)
    return False


_ABBREV = re.compile(r"^\$?\s*(\d+(?:\.\d+)?)\s*(K|M|MM|MN|MIL|B|BN)$", re.IGNORECASE)
_SCALE = {"K": 1e3, "M": 1e6, "MM": 1e6, "MN": 1e6, "MIL": 1e6, "B": 1e9, "BN": 1e9}


def parse_abbreviated(value: str) -> Optional[float]:
    """'1M', '2.5MM', '$500K' -> number. These are common in limits columns."""
    m = _ABBREV.match(value.strip().replace(",", ""))
    if not m:
        return None
    return float(m.group(1)) * _SCALE[m.group(2).upper()]


US_ZIP = re.compile(r"^\d{5}(-\d{4})?$")
