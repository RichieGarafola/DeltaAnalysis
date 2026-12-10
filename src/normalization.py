"""
Key normalization utilities.

Ensures consistent comparison across datasets that may have
inconsistent formatting, a common issue in exported business data.
"""
import math
import pandas as pd


def normalize_key_value(value) -> str:
    """
    Normalize a single key value to a clean, comparable string.

    Handles:
    - True None / float NaN
    - Whitespace padding
    - Float-formatted integers (e.g. "1234.0" → "1234")
    - String representations of null ("nan", "null", "none", "n/a")
    """
    # Catch None and float NaN
    if value is None:
        return "__BLANK__"
    if isinstance(value, float) and math.isnan(value):
        return "__BLANK__"

    s = str(value).strip()

    # Normalize string representations of null values
    if s == "" or s.lower() in ("nan", "none", "null", "na", "n/a", "<na>"):
        return "__BLANK__"

    # Strip accidental decimal artifacts from IDs stored as floats
    # e.g. Excel reads integer 1001 as 1001.0
    if s.endswith(".0"):
        try:
            s = str(int(float(s)))
        except (ValueError, OverflowError):
            pass

    return s


def normalize_key_series(series: pd.Series) -> pd.Series:
    """Apply normalize_key_value to every element of a Series."""
    return series.apply(normalize_key_value)


BLANK = "__BLANK__"

# Separator placed between composite-key parts. Each part is escaped first
# (see _escape_key_part) so no part can contain an unescaped separator.
KEY_SEPARATOR = "||"


def _escape_key_part(part: str) -> str:
    """
    Escape backslashes and pipes so composite keys are collision-proof.

    Without escaping, ('A||B', 'C') and ('A', 'B||C') would both encode
    to 'A||B||C'. After escaping, every literal '|' becomes '\\|', so the
    only unescaped '||' sequences are separators and decoding is unique.
    Parts that contain neither character are returned unchanged, so keys
    built from ordinary identifiers are identical to the v1.x encoding.
    """
    if "\\" in part or "|" in part:
        return part.replace("\\", "\\\\").replace("|", "\\|")
    return part


def build_composite_key(df: pd.DataFrame, key_cols: list) -> pd.Series:
    """
    Build a single composite key string from one or more columns.

    Columns are normalized, escaped, and joined with '||' so that
    ('A', 'B') and ('A||B',) cannot collide, and neither can
    ('A||B', 'C') and ('A', 'B||C').

    When every key part is blank the composite key is the BLANK sentinel,
    so fully blank composite keys are treated as missing identifiers
    (never matched to each other). Partially blank composite keys keep a
    per-part encoding; use key_completeness() to detect them.
    """
    if not key_cols:
        raise ValueError("At least one key column must be provided.")

    parts = [normalize_key_series(df[col]) for col in key_cols]
    keys = []
    for row in zip(*[p.values for p in parts]):
        if all(v == BLANK for v in row):
            keys.append(BLANK)
        else:
            keys.append(KEY_SEPARATOR.join(_escape_key_part(v) for v in row))
    return pd.Series(keys, index=df.index, name="__composite_key__", dtype=object)


def key_completeness(df: pd.DataFrame, key_cols: list) -> pd.Series:
    """
    Classify each row's match key as 'complete', 'partial', or 'blank'.

    complete : every key part has a value
    partial  : at least one, but not every, key part is blank
               (only possible with composite keys)
    blank    : every key part is blank
    """
    if not key_cols:
        raise ValueError("At least one key column must be provided.")
    blank_counts = sum(
        (normalize_key_series(df[col]) == BLANK).astype(int) for col in key_cols
    )
    n = len(key_cols)
    out = pd.Series("complete", index=df.index, dtype=object)
    out[(blank_counts > 0) & (blank_counts < n)] = "partial"
    out[blank_counts == n] = "blank"
    return out


def display_key(values) -> str:
    """
    Human-readable record identifier built from raw key values.

    Values are normalized (trimmed, float artifacts removed) and joined
    with ' | '. Blank parts are shown as '(blank)'.
    """
    shown = []
    for v in values:
        n = normalize_key_value(v)
        shown.append("(blank)" if n == BLANK else n)
    return " | ".join(shown)
