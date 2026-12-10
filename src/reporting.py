"""
Excel reporting module.

Builds an audit-grade, multi-tab Excel workbook from a DeltaResult.
Includes an Executive Narrative tab with auto-generated plain-English
summary language suitable for leadership briefings.
"""
from __future__ import annotations

import io
from datetime import datetime
from typing import Optional

import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

from src.delta_engine import DeltaResult
from src.normalization import BLANK, normalize_key_value


# ---------------------------------------------------------------------------
# Color palette
# ---------------------------------------------------------------------------

COLORS = {
    "navy":        "1F4E79",
    "med_blue":    "2F75B5",
    "light_blue":  "9DC3E6",
    "pale_blue":   "D9EAF7",
    "slate":       "44546A",
    "light_gray":  "F2F2F2",
    "white":       "FFFFFF",
}

_HEADER_COLORS = {
    "Executive Summary":                COLORS["slate"],
    "Analysis Metadata":                COLORS["slate"],
    "Comparison Rules":                 COLORS["slate"],
    "Delta Counts":                     COLORS["navy"],
    "Source Only Records":              COLORS["navy"],
    "Comparison Only Records":          COLORS["med_blue"],
    "Matched Records":                  COLORS["navy"],
    "Changed Records":                  COLORS["med_blue"],
    "Source Duplicate Keys":            COLORS["slate"],
    "Comparison Duplicate Keys":        COLORS["slate"],
    "Data Quality Flags":               COLORS["slate"],
    "Operational Summary":              COLORS["slate"],
    "Action Required Register":         COLORS["navy"],
    "Field-Level Differences":          COLORS["med_blue"],
    "Identity Reviews":                 COLORS["slate"],
    "Exception Rules":                  COLORS["slate"],
}

# Sheets added to the workbook only when an operational result is supplied.
OPERATIONAL_SHEETS = [
    "Operational Summary",
    "Action Required Register",
    "Field-Level Differences",
    "Identity Reviews",
    "Exception Rules",
]

# Shown in the operational workbook and dashboard. Keep factual: the tool
# reports data discrepancies; it makes no personnel determinations.
OPERATIONAL_DISCLAIMER = (
    "This register lists data discrepancies between two datasets under the comparison "
    "and classification rules recorded in this workbook. It does not determine employment, "
    "eligibility, clearance, access or compliance status. Each item requires review against "
    "the authoritative system of record before any action is taken."
)

_ROW_FILL_COLORS = {
    "Source Only Records":              COLORS["pale_blue"],
    "Comparison Only Records":          COLORS["pale_blue"],
    "Changed Records":                  COLORS["pale_blue"],
    "Source Duplicate Keys":            COLORS["light_gray"],
    "Comparison Duplicate Keys":        COLORS["light_gray"],
}


# ---------------------------------------------------------------------------
# Public: data coverage (pasted subsets)
# ---------------------------------------------------------------------------

PARTIAL_COVERAGE = "Partial selection (subset of records)"


def coverage_note(source_meta: Optional[dict], comparison_meta: Optional[dict]) -> Optional[str]:
    """
    Plain-English caveat when either dataset was declared a partial selection.

    Returns None when neither dataset is partial (e.g. both uploaded files),
    so outputs for uploaded files are unchanged.
    """
    partial = [label for label, meta in (("Source", source_meta), ("Comparison", comparison_meta))
               if meta and meta.get("data_coverage") == PARTIAL_COVERAGE]
    if not partial:
        return None
    which = " and ".join(partial)
    return (
        f"The {which} dataset{'s were' if len(partial) > 1 else ' was'} supplied as a partial "
        f"selection of records (pasted subset). Results describe only the records supplied: "
        f"a record reported as Source Only or Comparison Only may exist in the full "
        f"{'datasets' if len(partial) > 1 else partial[0] + ' dataset'}, and counts and "
        f"percentages do not describe the complete underlying system."
    )


# ---------------------------------------------------------------------------
# Public: summary DataFrame
# ---------------------------------------------------------------------------

def build_summary_df(result: DeltaResult) -> pd.DataFrame:
    """Produce a human-readable summary statistics table."""
    total_a = result.total_a
    total_b = result.total_b
    n_matched = len(result.matched)

    def pct(n: int, denom: int) -> str:
        if denom == 0:
            return "N/A"
        return f"{n / denom * 100:.1f}%"

    rows = [
        ("Source Dataset: Total Records",          total_a,                   ""),
        ("Comparison Dataset: Total Records",      total_b,                   ""),
        ("Source Only Records",                    len(result.only_in_a),     pct(len(result.only_in_a), total_a)),
        ("Comparison Only Records",                len(result.only_in_b),     pct(len(result.only_in_b), total_b)),
        ("Matched Records",                        n_matched,                 pct(n_matched, total_a)),
        ("Changed Records",                        len(result.changed),       pct(len(result.changed), n_matched) if n_matched else "N/A"),
        ("Source Duplicate Keys",                  len(result.duplicates_a),  pct(len(result.duplicates_a), total_a)),
        ("Comparison Duplicate Keys",              len(result.duplicates_b),  pct(len(result.duplicates_b), total_b)),
        ("Source Missing Keys",                    len(result.blank_keys_a),  pct(len(result.blank_keys_a), total_a)),
        ("Comparison Missing Keys",                len(result.blank_keys_b),  pct(len(result.blank_keys_b), total_b)),
    ]
    for label, n, denom in _v2_count_rows(result):
        rows.append((label, n, pct(n, denom)))

    return pd.DataFrame(rows, columns=["Metric", "Count", "% of Dataset Total"])


def _v2_count_rows(result: DeltaResult) -> list:
    """Extra count rows for v2.0 identity safeguards, shown only when relevant."""
    rows = []
    n_pa, n_pb = len(result.partial_keys_a), len(result.partial_keys_b)
    if n_pa or n_pb or result.partial_key_policy != "flag":
        rows += [("Source Partial Composite Keys", n_pa, result.total_a),
                 ("Comparison Partial Composite Keys", n_pb, result.total_b)]
    if result.duplicate_policy == "quarantine":
        rows += [("Source Quarantined Records", len(result.quarantined_a), result.total_a),
                 ("Comparison Quarantined Records", len(result.quarantined_b), result.total_b)]
    return rows


# ---------------------------------------------------------------------------
# Public: data quality flags
# ---------------------------------------------------------------------------

def build_data_quality_df(
    result: DeltaResult,
    file_a_name: str = "Source Dataset",
    file_b_name: str = "Comparison Dataset",
) -> pd.DataFrame:
    """
    Rows with identifier problems, one row per affected data row.

    Flags:
      Missing Identifier                              every key part blank
      Partially Missing Composite Identifier (...)    some key parts blank;
                                                      suffix says whether the
                                                      row was matched or excluded
      Ambiguous Identifier (excluded from matching)   duplicate_policy='quarantine'
    """
    rows: list[dict] = []

    def _flag_blank(row, key_cols):
        if all(normalize_key_value(row.get(c)) == BLANK for c in key_cols):
            return "Missing Identifier"
        return "Partially Missing Composite Identifier (excluded from matching)"

    for side, name, blank, partial, quarantined, keys in (
        ("Source", file_a_name, result.blank_keys_a, result.partial_keys_a, result.quarantined_a, result.key_cols_a),
        ("Comparison", file_b_name, result.blank_keys_b, result.partial_keys_b, result.quarantined_b, result.key_cols_b),
    ):
        for _, row in blank.iterrows():
            rows.append({"Dataset": side, "Filename": name, "Flag": _flag_blank(row, keys), **row.to_dict()})
        if result.partial_key_policy == "flag":
            for _, row in partial.iterrows():
                rows.append({"Dataset": side, "Filename": name,
                             "Flag": "Partially Missing Composite Identifier (matched)", **row.to_dict()})
        for _, row in quarantined.iterrows():
            rows.append({"Dataset": side, "Filename": name,
                         "Flag": "Ambiguous Identifier (excluded from matching)", **row.to_dict()})
    return pd.DataFrame(rows) if rows else pd.DataFrame(columns=["Dataset", "Filename", "Flag"])


# ---------------------------------------------------------------------------
# Public: field-change frequency
# ---------------------------------------------------------------------------

def build_change_frequency(result: DeltaResult) -> pd.DataFrame:
    """Count how many changed records differ in each compared field.

    ``result.changed`` holds before/after values only for the fields the
    comparison engine judged different in that record (always non-null
    strings); fields that matched are absent and appear as NaN placeholders.
    A field is therefore counted for a record when the engine populated its
    cells. Re-comparing the cells here would count NaN != NaN as a change.
    """
    if result.changed.empty or not result.compare_cols_a:
        return pd.DataFrame(columns=["Field", "Changes"])

    rows = []
    for col in result.compare_cols_a:
        a_col = f"{col} - Source"
        b_col = f"{col} - Comparison"
        if a_col in result.changed.columns and b_col in result.changed.columns:
            n_changed = (result.changed[a_col].notna() | result.changed[b_col].notna()).sum()
            rows.append({"Field": col, "Changes": int(n_changed)})

    if not rows:
        return pd.DataFrame(columns=["Field", "Changes"])
    df = pd.DataFrame(rows).sort_values("Changes", ascending=False).reset_index(drop=True)
    return df


# ---------------------------------------------------------------------------
# Public: Excel export
# ---------------------------------------------------------------------------

def export_to_excel(
    result: DeltaResult,
    file_a_name: str = "Source Dataset",
    file_b_name: str = "Comparison Dataset",
    source_prep_metadata: Optional[dict] = None,
    comparison_prep_metadata: Optional[dict] = None,
    operational=None,
) -> bytes:
    """
    Build a polished, multi-tab Excel workbook from a DeltaResult.
    Returns raw bytes for Streamlit download.

    source_prep_metadata / comparison_prep_metadata : optional dicts from
    prepare_dataframe_from_raw; when provided, their contents are appended
    to the Analysis Metadata tab.

    operational : optional OperationalResult (src.operational). When given,
    the five OPERATIONAL_SHEETS are added; the eleven standard sheets are
    always present and unchanged in structure.
    """
    run_timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")

    narrative    = _build_narrative(result, file_a_name, file_b_name, run_timestamp)
    note = coverage_note(source_prep_metadata, comparison_prep_metadata)
    if note:
        narrative.insert(1, ("Data Coverage", note))
    delta_counts = _build_delta_counts_df(result)

    dq_df = build_data_quality_df(result, file_a_name, file_b_name)

    metadata_df = _build_metadata_df(
        result, file_a_name, file_b_name, run_timestamp,
        source_prep_metadata, comparison_prep_metadata, operational,
    )
    rules_df    = _build_rules_df(result, operational)

    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        _write_narrative(narrative, writer)
        if operational is not None:
            _build_operational_summary_df(result, operational, file_a_name, file_b_name, note).to_excel(
                writer, sheet_name="Operational Summary", index=False)
            _write_sheet(operational.register_for_display(), writer, "Action Required Register")
        metadata_df.to_excel(writer,            sheet_name="Analysis Metadata",     index=False)
        rules_df.to_excel(writer,               sheet_name="Comparison Rules",      index=False)
        delta_counts.to_excel(writer,           sheet_name="Delta Counts",          index=False)
        _write_sheet(result.only_in_a,    writer, "Source Only Records")
        _write_sheet(result.only_in_b,    writer, "Comparison Only Records")
        _write_sheet(result.matched,      writer, "Matched Records")
        _write_sheet(result.changed,      writer, "Changed Records")
        _write_sheet(result.duplicates_a, writer, "Source Duplicate Keys")
        _write_sheet(result.duplicates_b, writer, "Comparison Duplicate Keys")
        _write_sheet(dq_df,               writer, "Data Quality Flags")
        if operational is not None:
            _write_sheet(result.field_differences, writer, "Field-Level Differences")
            _write_sheet(build_identity_reviews_df(result), writer, "Identity Reviews")
            from src.operational import rules_to_frame
            _write_sheet(_rules_sheet(rules_to_frame(operational.rules)), writer, "Exception Rules")

    # Post-process: styling
    buffer.seek(0)
    wb = load_workbook(buffer)
    _apply_styles(wb)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# ---------------------------------------------------------------------------
# Narrative builder
# ---------------------------------------------------------------------------

def _build_narrative(
    result: DeltaResult,
    file_a_name: str,
    file_b_name: str,
    run_timestamp: str,
) -> list[tuple[str, str]]:
    """
    Return a list of (label, text) pairs for the Executive Narrative tab.
    All numbers are filled in from the actual DeltaResult.
    """
    total_a   = result.total_a
    total_b   = result.total_b
    n_only_a  = len(result.only_in_a)
    n_only_b  = len(result.only_in_b)
    n_matched = len(result.matched)
    n_changed = len(result.changed)
    n_dup_a   = len(result.duplicates_a)
    n_dup_b   = len(result.duplicates_b)
    n_blank_a = len(result.blank_keys_a)
    n_blank_b = len(result.blank_keys_b)

    def pct(n, d):
        return f"{n / d * 100:.1f}%" if d else "N/A"

    key_label = " + ".join(result.key_cols_a) if result.key_cols_a else "configured match key(s)"

    overview = (
        f"A bidirectional reconciliation was performed between the source dataset ({file_a_name}, "
        f"{total_a:,} records) and the comparison dataset ({file_b_name}, {total_b:,} records). "
        f"Records were matched using the identifier field(s): {key_label}. "
        f"Analysis completed: {run_timestamp}."
    )

    matching = (
        f"Of the {total_a:,} source records, {n_matched:,} ({pct(n_matched, total_a)}) were "
        f"matched to a corresponding record in the comparison dataset. "
        f"{n_only_a:,} records ({pct(n_only_a, total_a)} of source) appear exclusively in "
        f"{file_a_name} and are absent from the comparison dataset; these may represent "
        f"withdrawn entries, pending submissions, or records not yet reflected in the comparison dataset. "
        f"{n_only_b:,} records ({pct(n_only_b, total_b)} of comparison) appear exclusively in "
        f"{file_b_name} and have no corresponding source entry; these may represent new "
        f"submissions, late arrivals, or records not yet posted to the source dataset."
    )

    if result.compare_cols_a:
        compare_label = ", ".join(result.compare_cols_a)
        if n_changed == 0:
            changes = (
                f"All {n_matched:,} matched records were identical across the compared fields "
                f"({compare_label}). No field-level differences were detected."
            )
        else:
            changes = (
                f"Of the {n_matched:,} matched records, {n_changed:,} ({pct(n_changed, n_matched)}) "
                f"contained at least one field-level difference in the following compared fields: "
                f"{compare_label}. Before and after values for each difference are detailed in the "
                f"'Changed Records' worksheet."
            )
    else:
        changes = (
            "Field-level comparison was not configured for this run. To identify value-level "
            "differences between matched records, re-run the analysis with one or more "
            "comparison fields selected."
        )

    if n_dup_a > 0 or n_dup_b > 0:
        duplicates = (
            f"{n_dup_a:,} source record(s) and {n_dup_b:,} comparison record(s) share a "
            f"match key with at least one other row in the same dataset. All duplicate rows are "
            f"documented in the identifier worksheets; "
            + (
                f"under strict duplicate handling, no duplicated identifier was matched: "
                f"{len(result.quarantined_a):,} source and {len(result.quarantined_b):,} comparison "
                f"row(s) were excluded from matching and listed in the Data Quality Flags worksheet. "
                if result.duplicate_policy == "quarantine" else
                f"only the first occurrence of each identifier was used in the matching process. "
            )
            + f"Duplicate submissions should be "
            f"investigated and resolved in the source system prior to any official reporting."
        )
    else:
        duplicates = (
            f"No duplicate identifiers were detected in either dataset. "
            f"Both {file_a_name} and {file_b_name} contain unique records per match key."
        )

    if n_blank_a > 0 or n_blank_b > 0:
        blanks = (
            f"{n_blank_a:,} source record(s) and {n_blank_b:,} comparison record(s) contained "
            f"a blank or null value in the match key field(s) and were excluded from the "
            f"reconciliation. These records are captured in the Data Quality Flags worksheet. "
            f"Source system corrections are required before these records can be included in "
            f"future analysis cycles."
        )
    else:
        blanks = (
            f"No missing identifier values were detected. All records in both datasets carried "
            f"valid, non-null match key values and were eligible for reconciliation."
        )

    recommendation = (
        f"Priority actions: "
        f"(1) Investigate {n_only_a:,} source-only record(s): confirm whether these represent "
        f"intentional removals, pending resubmissions, or data feed gaps. "
        f"(2) Validate {n_only_b:,} comparison-only record(s) against the authoritative source "
        f"of record before accepting as new entries. "
        f"(3) Review {n_changed:,} changed record(s) to determine whether "
        f"field-level differences reflect authorized updates or require correction. "
        f"(4) Resolve all data quality flags (duplicate identifiers and missing key values) "
        f"at the source system level."
    )

    n_pa, n_pb = len(result.partial_keys_a), len(result.partial_keys_b)
    if n_pa or n_pb:
        handling = ("were excluded from matching" if result.partial_key_policy == "exclude"
                    else "were matched using the populated key parts and are flagged for review")
        blanks += (
            f" In addition, {n_pa:,} source and {n_pb:,} comparison record(s) had a partially "
            f"blank composite identifier; these {handling}."
        )

    return [
        ("Analysis Overview",       overview),
        ("Matching Results",        matching),
        ("Field-Level Differences", changes),
        ("Duplicate Identifiers",   duplicates),
        ("Missing Identifiers",     blanks),
        ("Recommended Actions",     recommendation),
    ]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _build_delta_counts_df(result: DeltaResult) -> pd.DataFrame:
    """Flat reconciliation count table suitable for pivot tables and downstream reporting."""
    return pd.DataFrame([
        {"Category": "Source Dataset: Total Records",      "Count": result.total_a,              "Dataset": "Source"},
        {"Category": "Comparison Dataset: Total Records",  "Count": result.total_b,              "Dataset": "Comparison"},
        {"Category": "Source Only Records",                "Count": len(result.only_in_a),       "Dataset": "Source"},
        {"Category": "Comparison Only Records",            "Count": len(result.only_in_b),       "Dataset": "Comparison"},
        {"Category": "Matched Records",                    "Count": len(result.matched),         "Dataset": "Both"},
        {"Category": "Changed Records",                    "Count": len(result.changed),         "Dataset": "Both"},
        {"Category": "Source Duplicate Keys",              "Count": len(result.duplicates_a),    "Dataset": "Source"},
        {"Category": "Comparison Duplicate Keys",          "Count": len(result.duplicates_b),    "Dataset": "Comparison"},
        {"Category": "Source Missing Keys",                "Count": len(result.blank_keys_a),    "Dataset": "Source"},
        {"Category": "Comparison Missing Keys",            "Count": len(result.blank_keys_b),    "Dataset": "Comparison"},
    ])


def _write_sheet(df: pd.DataFrame, writer: pd.ExcelWriter, sheet_name: str) -> None:
    if df is not None and not df.empty:
        df.to_excel(writer, sheet_name=sheet_name, index=False)
    else:
        pd.DataFrame([["No records in this category."]]).to_excel(
            writer, sheet_name=sheet_name, index=False, header=False
        )


def _build_metadata_df(
    result: DeltaResult,
    file_a_name: str,
    file_b_name: str,
    run_timestamp: str,
    source_prep_metadata: Optional[dict] = None,
    comparison_prep_metadata: Optional[dict] = None,
    operational=None,
) -> pd.DataFrame:
    """Tabular run metadata for the Analysis Metadata tab."""
    rows = [
        ("Analysis Timestamp",              run_timestamp),
        ("Source Dataset",                  file_a_name),
        ("Source Sheet / Tab",              result.sheet_a or "Default (first sheet or CSV)"),
        ("Source Record Count",             str(result.total_a)),
        ("Comparison Dataset",              file_b_name),
        ("Comparison Sheet / Tab",          result.sheet_b or "Default (first sheet or CSV)"),
        ("Comparison Record Count",         str(result.total_b)),
        ("Match Key Fields (Source)",       ", ".join(result.key_cols_a) if result.key_cols_a else "None"),
        ("Match Key Fields (Comparison)",   ", ".join(result.key_cols_b) if result.key_cols_b else "None"),
        ("Comparison Fields (Source)",      ", ".join(result.compare_cols_a) if result.compare_cols_a else "None configured"),
        ("Comparison Fields (Comparison)",  ", ".join(result.compare_cols_b) if result.compare_cols_b else "None configured"),
        ("Comparison Rules Applied",        str(len(result.comparison_rules))),
        ("Parse Warnings",                  str(len(result.compare_parse_issues)) if result.compare_parse_issues is not None else "0"),
        ("Duplicate Key Handling",          _POLICY_LABELS[result.duplicate_policy]),
        ("Partially Blank Composite Keys",  _POLICY_LABELS[result.partial_key_policy]),
    ]
    if operational is not None:
        rows += [
            ("Analysis Profile",            operational.profile.title()),
            ("Exception Rules Applied",     str(sum(1 for r in operational.rules
                                                    if r.enabled and operational.profile in r.profiles))),
            ("Total Exceptions",            str(operational.total_exceptions)),
            ("Unique Affected Records",     str(operational.unique_records)),
        ]
        for role, cols in operational.field_roles.items():
            rows.append((f"Field Role: {role}", ", ".join(cols)))

    def _prep_rows(meta: dict, prefix: str) -> list:
        h = meta.get("header_row_selected", 0)
        end = meta.get("end_row_selected")
        input_rows = []
        if "input_method" in meta:
            input_rows.append((f"{prefix} Input Method", str(meta["input_method"])))
        if "paste_format" in meta:
            input_rows.append((f"{prefix} Pasted Format", str(meta["paste_format"])))
        if "data_coverage" in meta:
            input_rows.append((f"{prefix} Data Coverage", str(meta["data_coverage"])))
        return input_rows + [
            (f"{prefix} Header Row Selected",          str(h + 1)),
            (f"{prefix} Rows Dropped Above Header",    str(meta.get("rows_dropped_above_header", 0))),
            (f"{prefix} Blank Rows Dropped",           str(meta.get("rows_dropped_blank", 0))),
            (f"{prefix} End Row Selected",             str(end + 1) if end is not None else "Not applied"),
            (f"{prefix} Rows Dropped After End Row",   str(meta.get("rows_dropped_after_end_row", 0))),
            (f"{prefix} Prepared Row Count",           str(meta.get("rows_in_prepared", meta.get("final_row_count", "")))),
            (f"{prefix} Prepared Column Count",        str(meta.get("columns_in_prepared", meta.get("final_column_count", "")))),
            (f"{prefix} Blank Headers Renamed",        str(meta.get("blank_headers_renamed", 0))),
            (f"{prefix} Duplicate Headers Renamed",    str(meta.get("duplicate_headers_renamed", 0))),
        ]

    if source_prep_metadata:
        rows.extend(_prep_rows(source_prep_metadata, "Source"))

    if comparison_prep_metadata:
        rows.extend(_prep_rows(comparison_prep_metadata, "Comparison"))

    return pd.DataFrame(rows, columns=["Parameter", "Value"])


_POLICY_LABELS = {
    "keep_first": "Keep first occurrence (v1 default)",
    "quarantine": "Strict: exclude ambiguous identifiers from matching",
    "flag": "Match on populated parts and flag",
    "exclude": "Strict: exclude from matching",
}


def _build_rules_df(result: DeltaResult, operational=None) -> pd.DataFrame:
    """Tabular view of every comparison rule (field mapping and settings).

    Text-normalization columns appear only when at least one rule sets a
    text option, and a Field Role column only for operational runs, so the
    v1.x layout is unchanged for v1.x configurations.
    """
    if not result.comparison_rules:
        return pd.DataFrame(
            [["No comparison rules configured."]],
            columns=["Note"],
        )
    rows = []
    for rule in result.comparison_rules:
        rows.append({
            "Source Field":     rule.get("column_a", ""),
            "Comparison Field": rule.get("column_b", ""),
            "Type":             rule.get("type", "text"),
            "Tolerance":        rule.get("tolerance", "") if rule.get("tolerance") is not None else "",
            "Date Mode":        rule.get("date_mode", "") if rule.get("date_mode") is not None else "",
        })
    from src.comparison import _has_text_options
    if any(r.get("type", "text") == "text" and _has_text_options(r) for r in result.comparison_rules):
        for row, rule in zip(rows, result.comparison_rules):
            is_text = rule.get("type", "text") == "text"
            aliases = rule.get("aliases") or {}
            row["Text Mode"] = (rule.get("text_mode") or "normalized") if is_text else ""
            row["Case Insensitive"] = ("Yes" if rule.get("case_insensitive") else "No") if is_text else ""
            row["Collapse Whitespace"] = ("Yes" if rule.get("collapse_whitespace") else "No") if is_text else ""
            row["Aliases"] = "; ".join(f"{k} = {v}" for k, v in aliases.items()) if is_text else ""
    if operational is not None:
        role_of = {c: role for role, cols in operational.field_roles.items() for c in cols}
        for row in rows:
            row["Field Role"] = role_of.get(row["Source Field"], "")
    return pd.DataFrame(rows)


def _rules_sheet(df: pd.DataFrame) -> pd.DataFrame:
    """Readable column headers for the Exception Rules sheet."""
    return df.rename(columns={
        "rule_id": "Rule ID", "category": "Exception Category", "trigger": "Trigger",
        "priority": "Priority", "explanation": "Why Action Is Required",
        "recommended_action": "Recommended Follow-Up", "source_fields": "Source Fields",
        "comparison_fields": "Comparison Fields", "condition": "Condition",
        "dataset": "Dataset", "profiles": "Profiles", "enabled": "Enabled",
    })


def build_identity_reviews_df(result: DeltaResult) -> pd.DataFrame:
    """
    One row per data row with an identity issue, with its row number.

    Covers duplicate, missing, partially blank and quarantined identifiers.
    Row numbers are 1-based positions in the prepared dataset (header row
    excluded).
    """
    from src.normalization import display_key

    cols = ["Dataset", "Review Type", "Record Identifier", "Row Number", "Handling"]
    rn = result.row_numbers or {}
    rows: list[dict] = []
    dup_handling = ("Excluded from matching" if result.duplicate_policy == "quarantine"
                    else "First occurrence used for matching")
    partial_handling = ("Excluded from matching" if result.partial_key_policy == "exclude"
                        else "Matched on populated parts")
    for side, keys, sets in (
        ("Source", result.key_cols_a, [
            ("Duplicate Identifier", result.duplicates_a, "duplicates_a", dup_handling),
            ("Missing Identifier", result.blank_keys_a, "blank_keys_a", "Excluded from matching"),
            ("Partially Blank Composite Identifier", result.partial_keys_a, "partial_keys_a", partial_handling),
            ("Ambiguous Identifier", result.quarantined_a, "quarantined_a", "Excluded from matching"),
        ]),
        ("Comparison", result.key_cols_b, [
            ("Duplicate Identifier", result.duplicates_b, "duplicates_b", dup_handling),
            ("Missing Identifier", result.blank_keys_b, "blank_keys_b", "Excluded from matching"),
            ("Partially Blank Composite Identifier", result.partial_keys_b, "partial_keys_b", partial_handling),
            ("Ambiguous Identifier", result.quarantined_b, "quarantined_b", "Excluded from matching"),
        ]),
    ):
        for review, df, rn_name, handling in sets:
            if df is None or df.empty:
                continue
            numbers = rn.get(rn_name) or [""] * len(df)
            for (_, row), num in zip(df.iterrows(), numbers):
                rows.append({
                    "Dataset": side,
                    "Review Type": review,
                    "Record Identifier": display_key([row.get(c) for c in keys]),
                    "Row Number": num,
                    "Handling": handling,
                })
    return pd.DataFrame(rows, columns=cols)


def _build_operational_summary_df(result: DeltaResult, operational, file_a_name: str,
                                  file_b_name: str, coverage: Optional[str] = None) -> pd.DataFrame:
    """Operational Executive Summary: every figure derives from the results."""
    rows = [
        ("Notice", "", OPERATIONAL_DISCLAIMER),
        *([("Data Coverage", "Partial selection", coverage)] if coverage else []),
        ("Analysis Profile", operational.profile.title(), ""),
        ("Source Dataset", file_a_name, f"{result.total_a:,} records"),
        ("Comparison Dataset", file_b_name, f"{result.total_b:,} records"),
        ("Matched Records", len(result.matched), "Matched on identifier only, never on name"),
        ("Source Only Records", len(result.only_in_a), ""),
        ("Comparison Only Records", len(result.only_in_b), ""),
        ("Matched Records With Differences", len(result.changed), ""),
        ("Total Exceptions", operational.total_exceptions,
         "A record can carry more than one exception"),
        ("Unique Affected Records", operational.unique_records, ""),
    ]
    for _, r in operational.priority_summary.iterrows():
        rows.append((f"{r['Priority']} Priority Exceptions", int(r["Exceptions"]),
                     f"{int(r['Unique Records']):,} unique record(s)"))
    for _, r in operational.category_summary.iterrows():
        rows.append((f"Category: {r['Exception Category']}", int(r["Exceptions"]),
                     f"{r['Priority']} priority; {int(r['Unique Records']):,} unique record(s)"))
    return pd.DataFrame(rows, columns=["Measure", "Value", "Notes"])


def _write_narrative(
    narrative: list[tuple[str, str]],
    writer: pd.ExcelWriter,
) -> None:
    """Write the Executive Summary as a two-column label/text sheet."""
    rows = [{"Section": label, "Narrative": text} for label, text in narrative]
    pd.DataFrame(rows).to_excel(writer, sheet_name="Executive Summary", index=False)


def _apply_styles(wb) -> None:
    """Apply header colors, row alternation, column widths, and frozen panes."""
    white_bold = Font(color="FFFFFF", bold=True, size=11)
    thin_border = Border(
        bottom=Side(style="thin", color="CCCCCC")
    )

    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        fill_hex = _HEADER_COLORS.get(sheet_name, COLORS["navy"])
        header_fill = PatternFill(fill_type="solid", fgColor=fill_hex)
        alt_fill = PatternFill(fill_type="solid", fgColor=COLORS["light_gray"])
        row_highlight = _ROW_FILL_COLORS.get(sheet_name)
        highlight_fill = PatternFill(fill_type="solid", fgColor=row_highlight) if row_highlight else None

        # Header row
        for cell in ws[1]:
            cell.font = white_bold
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        ws.row_dimensions[1].height = 22

        # Formula-injection guard: this workbook contains data only. openpyxl
        # stores any string starting with "=" as a live formula, so an uploaded
        # value such as =HYPERLINK(...) would execute when opened. Store such
        # cells as plain text; the visible value is unchanged.
        for row in ws.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    cell.data_type = "s"

        # Data rows
        for row_idx, row in enumerate(ws.iter_rows(min_row=2), start=2):
            use_fill = highlight_fill if highlight_fill else (alt_fill if row_idx % 2 == 0 else None)
            for cell in row:
                cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
                cell.border = thin_border
                if use_fill:
                    cell.fill = use_fill

        if sheet_name == "Operational Summary":
            ws.column_dimensions["A"].width = 44
            ws.column_dimensions["B"].width = 28
            ws.column_dimensions["C"].width = 90
            ws.row_dimensions[2].height = 75
        # Narrative tab: wider text column, taller rows
        elif sheet_name == "Executive Summary":
            ws.column_dimensions["A"].width = 28
            ws.column_dimensions["B"].width = 100
            for row_idx in range(2, ws.max_row + 1):
                ws.row_dimensions[row_idx].height = 80
                for cell in ws[row_idx]:
                    cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
        else:
            # Auto-fit all other columns (capped at 60 chars)
            for col_idx, col_cells in enumerate(ws.columns, start=1):
                max_len = 0
                for cell in col_cells:
                    try:
                        cell_len = len(str(cell.value)) if cell.value is not None else 0
                        max_len = max(max_len, cell_len)
                    except Exception:
                        pass
                ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 4, 60)

        ws.freeze_panes = ws["A2"]
