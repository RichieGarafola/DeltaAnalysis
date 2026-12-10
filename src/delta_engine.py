"""
Core delta analysis engine.

Performs a bidirectional comparison between two DataFrames and
produces a structured DeltaResult containing every category of
difference needed for audit-grade reporting.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

import pandas as pd

from src.normalization import (
    BLANK,
    build_composite_key,
    display_key,
    key_completeness,
    normalize_key_value,
)

DUPLICATE_POLICIES = ("keep_first", "quarantine")
PARTIAL_KEY_POLICIES = ("flag", "exclude")

FIELD_DIFFERENCE_COLUMNS = [
    "Record Key",
    "Source Field",
    "Comparison Field",
    "Comparison Type",
    "Source Value (Original)",
    "Comparison Value (Original)",
    "Source Value (Compared As)",
    "Comparison Value (Compared As)",
    "Source Row",
    "Comparison Row",
]


# ---------------------------------------------------------------------------
# Result container
# ---------------------------------------------------------------------------

@dataclass
class DeltaResult:
    """Holds the full output of a delta comparison run."""

    only_in_a: pd.DataFrame
    only_in_b: pd.DataFrame
    matched: pd.DataFrame          # All common-key records, side-by-side
    changed: pd.DataFrame          # Matched records where compared fields differ
    duplicates_a: pd.DataFrame     # Rows sharing a key within the Source Dataset
    duplicates_b: pd.DataFrame     # Rows sharing a key within the Comparison Dataset
    blank_keys_a: pd.DataFrame     # Rows with blank/null keys in the Source Dataset
    blank_keys_b: pd.DataFrame     # Rows with blank/null keys in the Comparison Dataset

    key_cols_a: List[str]
    key_cols_b: List[str]
    compare_cols_a: List[str]      # Comparison field names from the Source Dataset
    compare_cols_b: List[str]      # Corresponding field names from the Comparison Dataset

    total_a: int                   # Original row count before any filtering
    total_b: int

    # v1.1 additions: optional, with defaults for backward compatibility
    comparison_rules: List[dict] = field(default_factory=list)
    sheet_a: Optional[str] = None
    sheet_b: Optional[str] = None
    compare_parse_issues: Optional[pd.DataFrame] = None

    # v2.0 additions: optional, with defaults for backward compatibility
    duplicate_policy: str = "keep_first"
    partial_key_policy: str = "flag"
    # Rows whose composite key has some, but not all, parts blank.
    # Under 'flag' they still take part in matching; under 'exclude' they
    # are also listed in blank_keys_a / blank_keys_b and are not matched.
    partial_keys_a: pd.DataFrame = field(default_factory=pd.DataFrame)
    partial_keys_b: pd.DataFrame = field(default_factory=pd.DataFrame)
    # Under duplicate_policy='quarantine': every row (in either dataset)
    # whose key is duplicated in Source or Comparison. These rows are
    # excluded from matched / only-in / changed results.
    quarantined_a: pd.DataFrame = field(default_factory=pd.DataFrame)
    quarantined_b: pd.DataFrame = field(default_factory=pd.DataFrame)
    # Long-format list of every field-level difference, preserving the
    # original values alongside the normalized values actually compared.
    field_differences: pd.DataFrame = field(
        default_factory=lambda: pd.DataFrame(columns=FIELD_DIFFERENCE_COLUMNS)
    )
    # 1-based data-row positions (within the prepared dataset) of the rows
    # in each output category, aligned with that category's DataFrame.
    row_numbers: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def run_delta(
    df_a: pd.DataFrame,
    df_b: pd.DataFrame,
    key_cols_a: List[str],
    key_cols_b: List[str],
    compare_cols_a: Optional[List[str]] = None,
    compare_cols_b: Optional[List[str]] = None,
    comparison_rules: Optional[List[dict]] = None,
    sheet_a: Optional[str] = None,
    sheet_b: Optional[str] = None,
    duplicate_policy: str = "keep_first",
    partial_key_policy: str = "flag",
    default_text_options: Optional[dict] = None,
) -> DeltaResult:
    """
    Run a full bidirectional delta analysis.

    Parameters
    ----------
    df_a, df_b           : Source DataFrames (read as strings recommended)
    key_cols_a/b         : Columns that uniquely identify a record in each file.
                           Matched positionally; first col in A pairs with
                           first col in B, etc.
    compare_cols_a/b     : Non-key columns to diff for changes.
                           Must be the same length; compared positionally.
    comparison_rules     : List of rule dicts controlling per-column comparison
                           type, tolerance, and date handling.  When None,
                           defaults to text comparison for all columns (same
                           behaviour as v1.0).
    sheet_a, sheet_b     : Excel sheet names used when reading each file;
                           stored on the result for reporting purposes only.
    duplicate_policy     : 'keep_first' (default, v1.x behaviour): the first
                           row of each duplicated key is used for matching
                           and every duplicate row is reported.
                           'quarantine' (strict): no row whose key is
                           duplicated in either dataset is matched; all such
                           rows, and their counterparts in the other
                           dataset, are reported in quarantined_a / _b.
    partial_key_policy   : 'flag' (default): rows whose composite key is
                           partially blank are matched as usual and listed in
                           partial_keys_a / _b. 'exclude': they are also
                           treated as missing identifiers and not matched.
    default_text_options : Text options (see src.comparison) applied to every
                           text rule that does not set them itself.

    Returns
    -------
    DeltaResult dataclass with all comparison categories populated.
    """
    compare_cols_a = compare_cols_a or []
    compare_cols_b = compare_cols_b or []

    # --- Validate inputs ---------------------------------------------------
    if duplicate_policy not in DUPLICATE_POLICIES:
        raise ValueError(
            f"Unknown duplicate_policy {duplicate_policy!r}; expected one of {DUPLICATE_POLICIES}."
        )
    if partial_key_policy not in PARTIAL_KEY_POLICIES:
        raise ValueError(
            f"Unknown partial_key_policy {partial_key_policy!r}; expected one of {PARTIAL_KEY_POLICIES}."
        )

    _validate_columns(df_a, key_cols_a, "Source Dataset")
    _validate_columns(df_b, key_cols_b, "Comparison Dataset")

    if len(key_cols_a) != len(key_cols_b):
        raise ValueError(
            f"Key column counts must match: "
            f"Source has {len(key_cols_a)}, Comparison has {len(key_cols_b)}."
        )

    if compare_cols_a or compare_cols_b:
        _validate_columns(df_a, compare_cols_a, "Source Dataset comparison fields")
        _validate_columns(df_b, compare_cols_b, "Comparison Dataset comparison fields")
        if len(compare_cols_a) != len(compare_cols_b):
            raise ValueError(
                f"Comparison column counts must match: "
                f"Source has {len(compare_cols_a)}, Comparison has {len(compare_cols_b)}."
            )

    total_a = len(df_a)
    total_b = len(df_b)

    # Build or normalise comparison rules
    rules = _normalise_rules(comparison_rules, compare_cols_a, compare_cols_b)
    rules = _apply_default_text_options(rules, default_text_options)
    _validate_rules(rules, df_a, df_b)

    # --- Build working copies with composite keys --------------------------
    # The index is the 0-based position in the prepared dataset; it is kept
    # until each output is finalised so row numbers can be reported.
    a = df_a.copy().reset_index(drop=True)
    b = df_b.copy().reset_index(drop=True)

    a["__key__"] = build_composite_key(a, key_cols_a)
    b["__key__"] = build_composite_key(b, key_cols_b)

    completeness_a = key_completeness(a, key_cols_a)
    completeness_b = key_completeness(b, key_cols_b)

    row_numbers: dict = {}

    def _finish(df: pd.DataFrame, name: str) -> pd.DataFrame:
        row_numbers[name] = [int(i) + 1 for i in df.index]
        return df.drop(columns=["__key__"]).reset_index(drop=True)

    partial_a = _finish(a[completeness_a == "partial"], "partial_keys_a")
    partial_b = _finish(b[completeness_b == "partial"], "partial_keys_b")

    # --- Separate missing-identifier rows ----------------------------------
    excluded_a = completeness_a == "blank"
    excluded_b = completeness_b == "blank"
    if partial_key_policy == "exclude":
        excluded_a |= completeness_a == "partial"
        excluded_b |= completeness_b == "partial"

    blank_a = _finish(a[excluded_a], "blank_keys_a")
    blank_b = _finish(b[excluded_b], "blank_keys_b")

    a = a[~excluded_a]
    b = b[~excluded_b]

    # --- Identify duplicates (full duplicate group, including first row) ----
    dup_mask_a = a.duplicated(subset=["__key__"], keep=False)
    dup_mask_b = b.duplicated(subset=["__key__"], keep=False)

    dupes_a = _finish(a[dup_mask_a].sort_values("__key__", kind="stable"), "duplicates_a")
    dupes_b = _finish(b[dup_mask_b].sort_values("__key__", kind="stable"), "duplicates_b")

    if duplicate_policy == "quarantine":
        # Exclude every key that is ambiguous on either side, together with
        # its counterpart rows, so no ambiguous record is matched.
        ambiguous = set(a.loc[dup_mask_a, "__key__"]) | set(b.loc[dup_mask_b, "__key__"])
        q_mask_a = a["__key__"].isin(ambiguous)
        q_mask_b = b["__key__"].isin(ambiguous)
        quarantined_a = _finish(a[q_mask_a].sort_values("__key__", kind="stable"), "quarantined_a")
        quarantined_b = _finish(b[q_mask_b].sort_values("__key__", kind="stable"), "quarantined_b")
        a_dedup = a[~q_mask_a]
        b_dedup = b[~q_mask_b]
    else:
        quarantined_a = pd.DataFrame()
        quarantined_b = pd.DataFrame()
        # Keep first occurrence of each key for matching
        a_dedup = a.drop_duplicates(subset=["__key__"], keep="first")
        b_dedup = b.drop_duplicates(subset=["__key__"], keep="first")

    # --- Set membership ----------------------------------------------------
    keys_a = set(a_dedup["__key__"])
    keys_b = set(b_dedup["__key__"])

    only_a_keys = keys_a - keys_b
    only_b_keys = keys_b - keys_a
    common_keys = keys_a & keys_b

    only_a = _finish(a_dedup[a_dedup["__key__"].isin(only_a_keys)], "only_in_a")
    only_b = _finish(b_dedup[b_dedup["__key__"].isin(only_b_keys)], "only_in_b")

    # --- Matched records (side-by-side) ------------------------------------
    matched_a_rows = a_dedup[a_dedup["__key__"].isin(common_keys)]
    row_numbers["matched_a"] = [int(i) + 1 for i in matched_a_rows.index]
    a_pos = {k: int(i) + 1 for i, k in zip(matched_a_rows.index, matched_a_rows["__key__"])}
    matched_a = matched_a_rows.set_index("__key__")
    matched_b = b_dedup[b_dedup["__key__"].isin(common_keys)].set_index("__key__")
    b_pos = {k: int(i) + 1 for i, k in zip(b_dedup.index, b_dedup["__key__"])}
    row_numbers["matched_b"] = [b_pos[k] for k in matched_a.index]

    a_prefixed = matched_a.rename(columns=lambda c: f"Source: {c}")
    b_prefixed = matched_b.rename(columns=lambda c: f"Comparison: {c}")
    matched_combined = (
        a_prefixed.join(b_prefixed, how="inner")
        .reset_index(drop=True)
    )

    # --- Changed records ---------------------------------------------------
    changed, parse_issues, field_diffs = _find_changed(
        matched_a, matched_b, common_keys,
        key_cols_a, rules, row_pos=(a_pos, b_pos),
    )

    parse_issues_df = pd.DataFrame(parse_issues) if parse_issues else None

    return DeltaResult(
        only_in_a=only_a,
        only_in_b=only_b,
        matched=matched_combined,
        changed=changed,
        duplicates_a=dupes_a,
        duplicates_b=dupes_b,
        blank_keys_a=blank_a,
        blank_keys_b=blank_b,
        key_cols_a=key_cols_a,
        key_cols_b=key_cols_b,
        compare_cols_a=compare_cols_a,
        compare_cols_b=compare_cols_b,
        total_a=total_a,
        total_b=total_b,
        comparison_rules=rules,
        sheet_a=sheet_a,
        sheet_b=sheet_b,
        compare_parse_issues=parse_issues_df,
        duplicate_policy=duplicate_policy,
        partial_key_policy=partial_key_policy,
        partial_keys_a=partial_a,
        partial_keys_b=partial_b,
        quarantined_a=quarantined_a,
        quarantined_b=quarantined_b,
        field_differences=field_diffs,
        row_numbers=row_numbers,
    )


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _normalise_rules(
    comparison_rules: Optional[List[dict]],
    compare_cols_a: List[str],
    compare_cols_b: List[str],
) -> List[dict]:
    """
    Return a validated rule list.

    If comparison_rules is None or empty, build a default text rule for each
    column pair, preserving v1.0 behaviour unchanged.
    """
    if comparison_rules:
        return comparison_rules
    return _build_default_rules(compare_cols_a, compare_cols_b)


def _build_default_rules(
    cols_a: List[str],
    cols_b: List[str],
) -> List[dict]:
    """Build text-type comparison rules for every column pair."""
    return [
        {"column_a": ca, "column_b": cb, "type": "text", "tolerance": None, "date_mode": None}
        for ca, cb in zip(cols_a, cols_b)
    ]


def _apply_default_text_options(rules: List[dict], options: Optional[dict]) -> List[dict]:
    """Merge default text options into text rules that do not set them."""
    if not options:
        return rules
    from src.comparison import TEXT_OPTION_KEYS

    merged = []
    for rule in rules:
        if rule.get("type", "text") == "text":
            extra = {
                k: v for k, v in options.items()
                if k in TEXT_OPTION_KEYS and rule.get(k) in (None, False, {}, "")
            }
            rule = {**rule, **extra}
        merged.append(rule)
    return merged


def _validate_rules(rules: List[dict], df_a: pd.DataFrame, df_b: pd.DataFrame) -> None:
    """Reject rules that reference missing columns or invalid settings.

    A rule naming a column that does not exist would otherwise compare an
    empty value against real data and silently report false differences.
    """
    from src.comparison import build_alias_lookup

    for rule in rules:
        col_a, col_b = rule.get("column_a"), rule.get("column_b")
        if col_a not in df_a.columns:
            raise ValueError(f"Comparison rule references Source column not found: {col_a!r}")
        if col_b not in df_b.columns:
            raise ValueError(f"Comparison rule references Comparison column not found: {col_b!r}")
        ctype = rule.get("type", "text")
        if ctype not in ("text", "numeric", "date"):
            raise ValueError(f"Unknown comparison type {ctype!r} for field {col_a!r}.")
        if ctype == "text":
            mode = rule.get("text_mode") or "normalized"
            if mode not in ("normalized", "exact"):
                raise ValueError(f"Unknown text_mode {mode!r} for field {col_a!r}.")
            build_alias_lookup(rule)  # raises on conflicting aliases


def _find_changed(
    matched_a: pd.DataFrame,
    matched_b: pd.DataFrame,
    common_keys: set,
    key_cols_a: List[str],
    rules: List[dict],
    row_pos: Optional[tuple] = None,
):
    """
    Return (changed_df, parse_issue_list) where any compared field differs.

    Uses comparison_rules for type-aware comparison; falls back to text when
    rules is empty (no comparison columns selected).
    """
    from src.comparison import _has_text_options, build_alias_lookup, compare_field_values

    empty_diffs = pd.DataFrame(columns=FIELD_DIFFERENCE_COLUMNS)
    if not rules:
        return pd.DataFrame(), [], empty_diffs

    # Pre-build alias lookups once per rule rather than once per value.
    prepared = []
    for rule in rules:
        if rule.get("type", "text") == "text" and _has_text_options(rule):
            rule = {**rule, "_alias_lookup": build_alias_lookup(rule)}
        prepared.append(rule)

    rows = []
    parse_issues = []
    diff_rows = []

    for key in sorted(common_keys):
        row_a = matched_a.loc[key]
        row_b = matched_b.loc[key]
        record_key = display_key([row_a.get(kc, "") for kc in key_cols_a])
        src_row = row_pos[0].get(key, "") if row_pos else ""
        cmp_row = row_pos[1].get(key, "") if row_pos else ""

        diffs = {}
        for rule in prepared:
            col_a = rule["column_a"]
            col_b = rule["column_b"]

            val_a = row_a.get(col_a, "")
            val_b = row_b.get(col_b, "")

            is_equal, str_a, str_b, issue = compare_field_values(val_a, val_b, rule)

            if issue:
                parse_issues.append({
                    "key": key,
                    "column_a": col_a,
                    "column_b": col_b,
                    "value_a": val_a,
                    "value_b": val_b,
                    "issue": issue,
                })

            if not is_equal:
                diffs[col_a] = (str_a, str_b)
                diff_rows.append({
                    "Record Key": record_key,
                    "Source Field": col_a,
                    "Comparison Field": col_b,
                    "Comparison Type": rule.get("type", "text"),
                    "Source Value (Original)": val_a,
                    "Comparison Value (Original)": val_b,
                    "Source Value (Compared As)": "" if str_a == BLANK else str_a,
                    "Comparison Value (Compared As)": "" if str_b == BLANK else str_b,
                    "Source Row": src_row,
                    "Comparison Row": cmp_row,
                })

        if diffs:
            record: dict = {}
            for kc in key_cols_a:
                record[f"Key: {kc}"] = row_a.get(kc, "")
            for col, (before, after) in diffs.items():
                record[f"{col} - Source"] = before
                record[f"{col} - Comparison"] = after
            rows.append(record)

    changed_df = pd.DataFrame(rows) if rows else pd.DataFrame()
    diffs_df = pd.DataFrame(diff_rows, columns=FIELD_DIFFERENCE_COLUMNS) if diff_rows else empty_diffs
    return changed_df, parse_issues, diffs_df


def _validate_columns(df: pd.DataFrame, cols: List[str], label: str) -> None:
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise ValueError(f"Columns not found in {label}: {missing}")
