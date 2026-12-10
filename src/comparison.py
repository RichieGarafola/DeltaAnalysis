"""
Field-level comparison utilities.

Provides type-aware value comparison supporting:
- Numeric: optional tolerance for rounding/currency differences
- Date: comparison precision control (date_only vs datetime_precision)
- Text: normalized string comparison (default), with optional
  case-insensitivity, internal-whitespace collapsing, value aliases,
  and an exact (verbatim) mode

Text options (all optional; omitting them reproduces v1.x behaviour)
--------------------------------------------------------------------
text_mode            'normalized' (default) trims leading/trailing whitespace,
                     treats '', 'nan', 'none', 'null', 'na', 'n/a', '<na>' as
                     blank, and strips float artifacts ('1001.0' -> '1001').
                     'exact' compares the values verbatim; only true
                     None/NaN and the empty string are treated as blank.
case_insensitive     bool. Compare case-folded values ('ACTIVE' == 'active').
collapse_whitespace  bool. Replace runs of internal whitespace with a single
                     space ('Full   Time' == 'Full Time').
aliases              dict {variant: canonical}. After the steps above, a value
                     equal to a (likewise normalized) variant is replaced by
                     its canonical form, so {'FT': 'Full Time'} makes 'FT'
                     equal 'Full Time'. Aliases are applied once (not
                     chained) and a variant mapped to two different
                     canonical values raises ValueError.

Steps are applied in a fixed order (blank handling, trim, whitespace
collapse, case-folding, alias lookup), so results are deterministic.

Date modes
----------
date_only           Compare only the calendar date; time components are
                    discarded. "2024-01-15 08:30" == "2024-01-15 14:00".
                    This is the default for the 'date' comparison type.
datetime_precision  Compare the full datetime including time. Strings
                    without an explicit time part are treated as midnight
                    (00:00:00), so "2024-01-15" == "2024-01-15 00:00:00"
                    but != "2024-01-15 06:00:00".
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Optional, Tuple

import pandas as pd


# ---------------------------------------------------------------------------
# Numeric parsing
# ---------------------------------------------------------------------------

_CURRENCY_STRIP = re.compile(r"[\$£€¥,\s]")
_PAREN_NEGATIVE = re.compile(r"^\(([0-9,.\s]+)\)$")


def parse_numeric(value) -> Tuple[Optional[float], bool]:
    """
    Parse a value as a float, stripping common currency/formatting characters.

    Handles: plain integers, comma-formatted numbers, currency symbols ($£€¥),
    parenthesised negatives like (1,000.00), and leading/trailing whitespace.

    Returns (float_value, True) on success, (None, False) on failure.
    Blank / NaN strings return (None, True) - treated as missing, not invalid.
    """
    if value is None:
        return None, True

    s = str(value).strip()
    if s == "" or s.lower() in ("nan", "none", "null", "n/a", "na"):
        return None, True

    # Parenthesised negative: (1,234.56) -> -1234.56
    paren_match = _PAREN_NEGATIVE.match(s)
    if paren_match:
        cleaned = _CURRENCY_STRIP.sub("", paren_match.group(1))
        try:
            return -float(cleaned), True
        except ValueError:
            return None, False

    cleaned = _CURRENCY_STRIP.sub("", s)
    try:
        return float(cleaned), True
    except ValueError:
        return None, False


# ---------------------------------------------------------------------------
# Date / datetime parsing
# ---------------------------------------------------------------------------

_BLANK_STRINGS = {"", "nan", "none", "null", "n/a", "na"}

_DATE_FORMATS = [
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%m/%d/%y",
    "%d/%m/%Y",
    "%Y%m%d",
    "%m-%d-%Y",
    "%d-%m-%Y",
    "%B %d, %Y",
    "%b %d, %Y",
]


def parse_date_value(value) -> Tuple[Optional[date], bool]:
    """
    Parse a value and return only its calendar date (time discarded).

    Used by date_only comparison mode.

    Returns (date_object, True) on success, (None, False) on failure.
    Blank / NaN strings return (None, True) - missing, not invalid.
    """
    if value is None:
        return None, True

    s = str(value).strip()
    if s.lower() in _BLANK_STRINGS:
        return None, True

    try:
        return pd.to_datetime(s, dayfirst=False).date(), True
    except (ValueError, TypeError):
        pass

    try:
        return pd.to_datetime(s, dayfirst=True).date(), True
    except (ValueError, TypeError):
        pass

    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date(), True
        except ValueError:
            continue

    return None, False


def parse_datetime_value(value) -> Tuple[Optional[datetime], bool]:
    """
    Parse a value as a full datetime, preserving time components.

    Used by datetime_precision comparison mode. Values without an explicit
    time part are treated as midnight (00:00:00).

    Returns (datetime_object, True) on success, (None, False) on failure.
    Blank / NaN strings return (None, True) - missing, not invalid.
    """
    if value is None:
        return None, True

    s = str(value).strip()
    if s.lower() in _BLANK_STRINGS:
        return None, True

    try:
        return pd.to_datetime(s, dayfirst=False).to_pydatetime(), True
    except (ValueError, TypeError):
        pass

    try:
        return pd.to_datetime(s, dayfirst=True).to_pydatetime(), True
    except (ValueError, TypeError):
        pass

    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt), True
        except ValueError:
            continue

    return None, False


# ---------------------------------------------------------------------------
# Field comparison
# ---------------------------------------------------------------------------

def compare_field_values(
    val_a,
    val_b,
    rule: dict,
) -> Tuple[bool, str, str, Optional[str]]:
    """
    Compare two field values according to a comparison rule.

    Parameters
    ----------
    val_a, val_b : Raw values from the Source and Comparison datasets.
    rule         : Dict with keys:
                   - type       : 'text' | 'numeric' | 'date'  (default 'text')
                   - tolerance  : float, used when type == 'numeric'
                   - date_mode  : 'date_only' | 'datetime_precision'
                                  (default 'date_only' when type == 'date')

    Returns
    -------
    (is_equal, str_a, str_b, issue_note)

    is_equal    : True if the values are considered equal under the rule
    str_a       : Normalised display string for the Source value
    str_b       : Normalised display string for the Comparison value
    issue_note  : Non-None string describing a parse warning, if any
    """
    ctype = rule.get("type", "text")

    if ctype == "numeric":
        return _compare_numeric(val_a, val_b, rule)
    if ctype == "date":
        return _compare_date(val_a, val_b, rule)
    if _has_text_options(rule):
        return _compare_text_configured(val_a, val_b, rule)
    return _compare_text(val_a, val_b)


# ---------------------------------------------------------------------------
# Configurable text comparison
# ---------------------------------------------------------------------------

TEXT_OPTION_KEYS = ("text_mode", "case_insensitive", "collapse_whitespace", "aliases")
_TEXT_MODES = ("normalized", "exact")
_WS_RUN = re.compile(r"\s+")


def _has_text_options(rule: dict) -> bool:
    return bool(
        (rule.get("text_mode") or "normalized") != "normalized"
        or rule.get("case_insensitive")
        or rule.get("collapse_whitespace")
        or rule.get("aliases")
    )


def _is_missing(value) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def _base_text(value, mode: str) -> Optional[str]:
    """Blank handling + trimming for one value. Returns None for blank."""
    from src.normalization import BLANK, normalize_key_value

    if mode == "exact":
        if _is_missing(value):
            return None
        s = str(value)
        return None if s == "" else s
    n = normalize_key_value(value)
    return None if n == BLANK else n


def _shape_text(s: str, rule: dict) -> str:
    if rule.get("collapse_whitespace"):
        s = _WS_RUN.sub(" ", s).strip() if (rule.get("text_mode") or "normalized") != "exact" \
            else _WS_RUN.sub(" ", s)
    if rule.get("case_insensitive"):
        s = s.casefold()
    return s


def build_alias_lookup(rule: dict) -> dict:
    """
    Build {normalized variant: normalized canonical} for a text rule.

    Variants and canonicals are normalized with the same options as the
    values being compared. Raises ValueError when one variant would map to
    two different canonical values.
    """
    aliases = rule.get("aliases") or {}
    mode = rule.get("text_mode") or "normalized"
    lookup: dict = {}
    for variant, canonical in aliases.items():
        v = _base_text(variant, mode)
        c = _base_text(canonical, mode)
        if v is None or c is None:
            raise ValueError(
                f"Alias entries must not be blank (got {variant!r} -> {canonical!r})."
            )
        v = _shape_text(v, rule)
        c = _shape_text(c, rule)
        if v in lookup and lookup[v] != c:
            raise ValueError(
                f"Conflicting aliases for {variant!r}: maps to both "
                f"{lookup[v]!r} and {c!r}."
            )
        lookup[v] = c
    return lookup


def normalize_text_value(value, rule: dict, alias_lookup: Optional[dict] = None) -> str:
    """
    Return the comparison form of a text value under a rule ('' if blank).

    alias_lookup may be passed pre-built (see build_alias_lookup) to avoid
    rebuilding it for every value.
    """
    mode = rule.get("text_mode") or "normalized"
    if mode not in _TEXT_MODES:
        raise ValueError(f"Unknown text_mode {mode!r}; expected one of {_TEXT_MODES}.")
    s = _base_text(value, mode)
    if s is None:
        return ""
    s = _shape_text(s, rule)
    if alias_lookup is None:
        alias_lookup = build_alias_lookup(rule)
    return alias_lookup.get(s, s)


def _compare_text_configured(val_a, val_b, rule: dict) -> Tuple[bool, str, str, Optional[str]]:
    lookup = rule.get("_alias_lookup")
    if lookup is None:
        lookup = build_alias_lookup(rule)
    s_a = normalize_text_value(val_a, rule, lookup)
    s_b = normalize_text_value(val_b, rule, lookup)
    return s_a == s_b, s_a, s_b, None


# ---------------------------------------------------------------------------
# Type-specific helpers
# ---------------------------------------------------------------------------

def _compare_text(val_a, val_b) -> Tuple[bool, str, str, Optional[str]]:
    from src.normalization import normalize_key_value
    s_a = normalize_key_value(val_a)
    s_b = normalize_key_value(val_b)
    return s_a == s_b, s_a, s_b, None


def _compare_numeric(val_a, val_b, rule: dict) -> Tuple[bool, str, str, Optional[str]]:
    tolerance = rule.get("tolerance", 0.0) or 0.0
    n_a, ok_a = parse_numeric(val_a)
    n_b, ok_b = parse_numeric(val_b)

    issue = None
    if not ok_a and not ok_b:
        issue = f"Could not parse either value as numeric: '{val_a}' / '{val_b}'"
    elif not ok_a:
        issue = f"Could not parse Source value as numeric: '{val_a}'"
    elif not ok_b:
        issue = f"Could not parse Comparison value as numeric: '{val_b}'"

    if issue:
        from src.normalization import normalize_key_value
        s_a = normalize_key_value(val_a)
        s_b = normalize_key_value(val_b)
        return s_a == s_b, s_a, s_b, issue

    if n_a is None and n_b is None:
        return True, "", "", None

    if n_a is None or n_b is None:
        s_a = "" if n_a is None else str(n_a)
        s_b = "" if n_b is None else str(n_b)
        return False, s_a, s_b, None

    diff = abs(n_a - n_b)
    is_equal = diff <= tolerance
    return is_equal, str(n_a), str(n_b), None


def _compare_date(val_a, val_b, rule: dict) -> Tuple[bool, str, str, Optional[str]]:
    """
    Compare two date/datetime values.

    date_mode='date_only' (default): strip time, compare calendar dates only.
    date_mode='datetime_precision':  compare full datetime including time.
    """
    mode = rule.get("date_mode") or "date_only"

    if mode == "datetime_precision":
        return _compare_datetime_precision(val_a, val_b)
    return _compare_date_only(val_a, val_b)


def _compare_date_only(val_a, val_b) -> Tuple[bool, str, str, Optional[str]]:
    d_a, ok_a = parse_date_value(val_a)
    d_b, ok_b = parse_date_value(val_b)
    return _finish_date_compare(val_a, val_b, d_a, ok_a, d_b, ok_b)


def _compare_datetime_precision(val_a, val_b) -> Tuple[bool, str, str, Optional[str]]:
    d_a, ok_a = parse_datetime_value(val_a)
    d_b, ok_b = parse_datetime_value(val_b)
    return _finish_date_compare(val_a, val_b, d_a, ok_a, d_b, ok_b)


def _finish_date_compare(
    raw_a, raw_b, d_a, ok_a, d_b, ok_b
) -> Tuple[bool, str, str, Optional[str]]:
    issue = None
    if not ok_a and not ok_b:
        issue = f"Could not parse either value as date: '{raw_a}' / '{raw_b}'"
    elif not ok_a:
        issue = f"Could not parse Source value as date: '{raw_a}'"
    elif not ok_b:
        issue = f"Could not parse Comparison value as date: '{raw_b}'"

    if issue:
        from src.normalization import normalize_key_value
        return normalize_key_value(raw_a) == normalize_key_value(raw_b), \
               normalize_key_value(raw_a), normalize_key_value(raw_b), issue

    if d_a is None and d_b is None:
        return True, "", "", None

    if d_a is None or d_b is None:
        s_a = "" if d_a is None else str(d_a)
        s_b = "" if d_b is None else str(d_b)
        return False, s_a, s_b, None

    is_equal = d_a == d_b
    return is_equal, str(d_a), str(d_b), None
