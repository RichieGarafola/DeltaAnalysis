"""
Streamlit UI building blocks for the Operational Data profile and the
v2.0 comparison settings. Kept separate from app.py so the General
workflow in app.py stays close to v1.x.

Nothing here stores uploaded data outside st.session_state or writes
record-level values to logs.
"""
from __future__ import annotations

import hashlib
from typing import Dict, List, Optional, Tuple

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src.operational import (
    PRIORITIES,
    ROLE_LABELS,
    OperationalResult,
    count_unique_records,
    default_operational_rules,
    rules_from_frame,
    rules_to_frame,
    suggest_column_mapping,
    suggest_field_roles,
)

PROFILE_GENERAL = "General"
PROFILE_OPERATIONAL = "Operational Data"
NO_COMPARE = "(do not compare)"
ALL_TEXT_FIELDS = "(all text fields)"
_ROLE_BY_LABEL = {v: k for k, v in ROLE_LABELS.items()}
# Context columns copied onto each exception for filtering (label -> role)
CONTEXT_ROLES = {"Status": "status", "Department": "department", "Contract": "contract"}


def _digest(*parts) -> str:
    return hashlib.sha1(repr(parts).encode("utf-8")).hexdigest()[:10]


# ---------------------------------------------------------------------------
# Deployment / privacy notice
# ---------------------------------------------------------------------------

DEPLOYMENT_NOTICE = (
    "**Data handling.** Uploaded files are processed in memory for this session only and are "
    "not saved by the application. **The public demo site is for fictional or non-sensitive "
    "data only. Do not upload real employee, HR, personnel-access or other sensitive records "
    "to it.** Authorized operational data should be processed with a local installation, "
    "or with an organizational deployment that has authentication, access controls, retention "
    "controls and a security assessment. DeltaAnalysis is a reconciliation aid, not a secured "
    "HR information system."
)


def render_profile_notice(profile: str) -> None:
    if profile == PROFILE_OPERATIONAL:
        st.warning(DEPLOYMENT_NOTICE)
        st.caption(
            "The Operational profile classifies data discrepancies into an Action Required "
            "register. It does not determine employment, eligibility, clearance or access status."
        )


# ---------------------------------------------------------------------------
# Identity safeguards
# ---------------------------------------------------------------------------

def identity_controls(profile: str, multi_key: bool) -> Tuple[str, str]:
    """Duplicate and partial-key policies. Strict defaults for Operational."""
    strict = profile == PROFILE_OPERATIONAL
    with st.expander("Identity safeguards", expanded=strict):
        c1, c2 = st.columns(2)
        with c1:
            dup = st.radio(
                "Duplicate identifiers",
                options=["quarantine", "keep_first"],
                index=0 if strict else 1,
                format_func=lambda v: {
                    "quarantine": "Strict: exclude ambiguous identifiers from matching",
                    "keep_first": "Keep first occurrence (v1 behaviour)",
                }[v],
                key=f"dup_policy_{profile}",
                help=(
                    "Strict mode never matches a record whose identifier appears more than once "
                    "in either dataset; those records are listed for review instead."
                ),
            )
        with c2:
            partial = st.radio(
                "Partially blank composite keys",
                options=["exclude", "flag"],
                index=0 if strict else 1,
                format_func=lambda v: {
                    "exclude": "Strict: treat as missing identifier",
                    "flag": "Match on populated parts and flag",
                }[v],
                key=f"partial_policy_{profile}",
                disabled=not multi_key,
                help="Applies only when more than one match key column is selected.",
            )
        st.caption(
            "Records are matched only on the selected identifier columns, never on names. "
            "Rows with blank identifiers are never matched and are listed under Data Quality Flags."
        )
    return dup, partial


# ---------------------------------------------------------------------------
# Field mapping (Operational)
# ---------------------------------------------------------------------------

def mapping_editor(
    df_a: pd.DataFrame, df_b: pd.DataFrame, key_cols_a: List[str], key_cols_b: List[str]
) -> dict:
    """
    One editable table: Source field -> Comparison field, type, role, required.

    Suggestions (matching names, then unique role matches) are pre-filled
    and must be confirmed by the analyst.
    """
    cols_a = [c for c in df_a.columns if c not in key_cols_a]
    cols_b = [c for c in df_b.columns if c not in key_cols_b]
    mapping = suggest_column_mapping(cols_a, cols_b)
    roles = suggest_field_roles(cols_a)
    role_of = {c: role for role, cs in roles.items() for c in cs}

    base = pd.DataFrame({
        "Source Field": pd.Series(cols_a, dtype="string"),
        "Compare With": pd.Series([mapping.get(c, NO_COMPARE) for c in cols_a], dtype="string"),
        "Type": pd.Series(["date" if role_of.get(c) == "date" else "text" for c in cols_a], dtype="string"),
        "Field Role": pd.Series([ROLE_LABELS.get(role_of.get(c), "") for c in cols_a], dtype="string"),
        "Required": pd.Series([False] * len(cols_a), dtype="bool"),
    })
    edited = st.data_editor(
        base,
        key=f"op_mapping_{_digest(cols_a, cols_b)}",
        hide_index=True,
        disabled=["Source Field"],
        column_config={
            "Compare With": st.column_config.SelectboxColumn(
                "Compare With", options=[NO_COMPARE] + cols_b, required=True,
                help="The Comparison dataset column holding the same attribute.",
            ),
            "Type": st.column_config.SelectboxColumn(
                "Type", options=["text", "numeric", "date"], required=True,
            ),
            "Field Role": st.column_config.SelectboxColumn(
                "Field Role", options=[""] + list(ROLE_LABELS.values()),
                help="Assigns the Action Required category used for differences in this field.",
            ),
            "Required": st.column_config.CheckboxColumn(
                "Required", help="Flag records where this field is blank (in either dataset).",
            ),
        },
    )
    st.caption(
        "Suggested mappings and roles are based on column names only. Review each row before "
        "running. Rows set to “(do not compare)” are not compared, but can still be required."
    )

    compare_a, compare_b, types = [], [], {}
    field_roles: Dict[str, List[str]] = {}
    required_a, required_b = [], []
    used_b = set()
    duplicate_targets = []
    for rec in edited.to_dict("records"):
        ca = rec["Source Field"]
        cb = rec.get("Compare With") or NO_COMPARE
        role = _ROLE_BY_LABEL.get(rec.get("Field Role") or "")
        if cb != NO_COMPARE and not pd.isna(cb):
            if cb in used_b:
                duplicate_targets.append(cb)
            used_b.add(cb)
            compare_a.append(ca)
            compare_b.append(cb)
            types[ca] = rec.get("Type") or "text"
        if role:
            field_roles.setdefault(role, []).append(ca)
        if bool(rec.get("Required")):
            required_a.append(ca)
            if cb != NO_COMPARE and not pd.isna(cb):
                required_b.append(cb)
    if duplicate_targets:
        st.info(
            "More than one Source field is compared with: "
            + ", ".join(sorted(set(duplicate_targets)))
            + ". This is allowed, but check that it is intended."
        )
    return {
        "compare_cols_a": compare_a,
        "compare_cols_b": compare_b,
        "types": types,
        "field_roles": field_roles,
        "required_a": required_a,
        "required_b": required_b,
    }


# ---------------------------------------------------------------------------
# Text comparison rules (both profiles)
# ---------------------------------------------------------------------------

def text_rule_controls(field_labels: List[str], profile: str) -> Tuple[dict, Dict[str, dict]]:
    """
    Text normalization settings and value aliases.

    Returns (default_text_options, per_field_aliases) where
    per_field_aliases maps a field label to {variant: canonical}.
    Operational defaults are case-insensitive with whitespace collapsing;
    General defaults reproduce v1.x behaviour.
    """
    op = profile == PROFILE_OPERATIONAL
    st.markdown("**Text fields**")
    t1, t2, t3 = st.columns(3)
    with t1:
        mode = st.selectbox(
            "Text matching",
            options=["normalized", "exact"],
            format_func=lambda v: {
                "normalized": "Normalized (trim spaces; treat null-like values as blank)",
                "exact": "Exact (compare values exactly as written)",
            }[v],
            key=f"text_mode_{profile}",
        )
    with t2:
        case_insensitive = st.checkbox("Ignore letter case", value=op, key=f"text_ci_{profile}")
    with t3:
        collapse = st.checkbox(
            "Collapse repeated internal spaces", value=op, key=f"text_ws_{profile}",
        )

    st.markdown("**Value aliases** (optional): treat a variant as equal to a standard value, e.g. `FT` = `Full Time`.")
    alias_base = pd.DataFrame({
        "Field": pd.Series(dtype="string"),
        "Variant": pd.Series(dtype="string"),
        "Standard Value": pd.Series(dtype="string"),
    })
    aliases_df = st.data_editor(
        alias_base,
        key=f"aliases_{profile}_{_digest(field_labels)}",
        num_rows="dynamic",
        hide_index=True,
        column_config={
            "Field": st.column_config.SelectboxColumn(
                "Field", options=[ALL_TEXT_FIELDS] + field_labels,
                help="Leave blank or choose “(all text fields)” to apply everywhere.",
            ),
        },
    )
    global_aliases: dict = {}
    per_field: Dict[str, dict] = {}
    for rec in aliases_df.to_dict("records"):
        v, c = rec.get("Variant"), rec.get("Standard Value")
        if v is None or c is None or pd.isna(v) or pd.isna(c) or not str(v).strip() or not str(c).strip():
            continue
        fld = rec.get("Field")
        if fld is None or pd.isna(fld) or fld in ("", ALL_TEXT_FIELDS):
            global_aliases[str(v)] = str(c)
        else:
            per_field.setdefault(fld, {})[str(v)] = str(c)
    st.caption(
        "Text rules are applied in a fixed order (blank handling, trimming, space collapsing, "
        "case, aliases). Original values are kept in the results next to the compared values."
    )
    options = {"text_mode": mode, "case_insensitive": case_insensitive,
               "collapse_whitespace": collapse, "aliases": global_aliases}
    return options, per_field


def build_comparison_rules(
    pairs: List[Tuple[str, str]],
    labels: List[str],
    types: Dict[str, str],
    numeric_tolerance: float,
    date_mode: str,
    per_field_aliases: Dict[str, dict],
    global_aliases: dict,
) -> List[dict]:
    """Explicit rule list; per-field aliases extend (and override) global ones."""
    rules = []
    for label, (ca, cb) in zip(labels, pairs):
        ctype = types.get(label, "text")
        rule = {"column_a": ca, "column_b": cb, "type": ctype,
                "tolerance": numeric_tolerance if ctype == "numeric" else None,
                "date_mode": date_mode if ctype == "date" else None}
        if ctype == "text" and label in per_field_aliases:
            rule["aliases"] = {**global_aliases, **per_field_aliases[label]}
        rules.append(rule)
    return rules


# ---------------------------------------------------------------------------
# Exception rules (Operational)
# ---------------------------------------------------------------------------

def exception_rules_editor(field_roles: Dict[str, List[str]], required_a: List[str],
                           required_b: List[str]):
    defaults = default_operational_rules(field_roles, required_a, required_b)
    frame = rules_to_frame(defaults)
    with st.expander(f"Action Required rules ({len(defaults)})", expanded=False):
        st.caption(
            "Rules are generated from the field roles and required fields above. You can change "
            "category names, priorities, wording and enable or disable rules. Changing the field "
            "roles regenerates this table."
        )
        edited = st.data_editor(
            frame,
            key=f"op_rules_{_digest(field_roles, required_a, required_b)}",
            hide_index=True,
            disabled=["rule_id", "trigger", "source_fields", "comparison_fields",
                      "condition", "dataset", "profiles"],
            column_order=["enabled", "rule_id", "category", "priority", "trigger",
                          "source_fields", "condition", "explanation", "recommended_action"],
            column_config={
                "enabled": st.column_config.CheckboxColumn("On"),
                "rule_id": "Rule ID",
                "category": "Exception Category",
                "priority": st.column_config.SelectboxColumn("Priority", options=list(PRIORITIES),
                                                             required=True),
                "trigger": "Trigger",
                "source_fields": "Fields",
                "condition": "Condition",
                "explanation": st.column_config.TextColumn("Why Action Is Required", width="large"),
                "recommended_action": st.column_config.TextColumn("Recommended Follow-Up", width="large"),
            },
        )
    try:
        return rules_from_frame(edited)
    except ValueError as exc:
        st.error(f"Exception rule configuration error: {exc}. Default rules will be used.")
        return defaults


def context_roles_from(field_roles: Dict[str, List[str]]) -> Dict[str, str]:
    return {label: field_roles[role][0] for label, role in CONTEXT_ROLES.items() if field_roles.get(role)}


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------

_PRIORITY_COLORS = {"High": "#1F4E79", "Medium": "#2F75B5", "Low": "#9DC3E6"}


def render_action_required_metrics(op: OperationalResult) -> None:
    reg = op.register
    high = reg[reg["Priority"] == "High"] if not reg.empty else reg
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total Exceptions", f"{op.total_exceptions:,}",
              help="One record can carry several exceptions.")
    c2.metric("Unique Affected Records", f"{op.unique_records:,}")
    c3.metric("High Priority Exceptions", f"{len(high):,}")
    c4.metric("Exception Categories", f"{len(op.category_summary):,}")


def render_action_required(op: OperationalResult, csv_download) -> None:
    reg = op.register
    st.markdown(
        "Each row is one exception under the configured rules. A record can appear more than once "
        "when several fields differ. Review status starts as **Unreviewed**."
    )
    st.caption(
        "This register lists data discrepancies only. It does not determine employment, "
        "eligibility, clearance or access status."
    )
    if reg.empty:
        st.success("No exceptions were raised under the configured rules.")
        return

    filters = [("Exception Category", "Category"), ("Priority", "Priority")] + \
              [(c, c) for c in op.context_columns]
    cols = st.columns(len(filters))
    view = reg
    for (col, label), slot in zip(filters, cols):
        options = sorted(v for v in reg[col].dropna().astype(str).unique() if v != "")
        if col == "Priority":
            options = [p for p in PRIORITIES if p in options]
        chosen = slot.multiselect(label, options=options, key=f"ar_filter_{col}")
        if chosen:
            view = view[view[col].astype(str).isin(chosen)]

    st.markdown(
        f"Showing **{len(view):,}** of {len(reg):,} exceptions, affecting "
        f"**{count_unique_records(view):,}** unique record(s)."
    )

    summary = (view.groupby(["Exception Category", "Priority"], sort=False).size()
               .reset_index(name="Exceptions"))
    if not summary.empty:
        summary = summary.sort_values("Exceptions", ascending=True)
        fig = go.Figure(go.Bar(
            x=summary["Exceptions"], y=summary["Exception Category"], orientation="h",
            marker_color=[_PRIORITY_COLORS.get(p, "#2F75B5") for p in summary["Priority"]],
            text=summary["Exceptions"], textposition="outside",
            customdata=summary["Priority"],
            hovertemplate="%{y} (%{customdata} priority): %{x:,}<extra></extra>",
        ))
        fig.update_layout(
            margin=dict(l=20, r=40, t=10, b=30), height=max(220, 28 * len(summary) + 60),
            plot_bgcolor="white", paper_bgcolor="white", xaxis=dict(gridcolor="#EEEEEE"),
            xaxis_title="Exceptions", font=dict(size=11),
        )
        st.plotly_chart(fig)
        st.caption("Bar shade shows priority: darkest is High, lightest is Low.")

    display = view.drop(columns=["_identity"], errors="ignore")
    st.dataframe(display, hide_index=True)
    csv_download("Action Required Register (filtered)", display, "action_required_register.csv")


def render_field_differences(result, csv_download) -> None:
    fd = result.field_differences
    st.markdown(
        "Every field-level difference on matched records, one row per field. **Original** "
        "columns show the uploaded values; **Compared As** columns show the values after the "
        "configured text, numeric or date rules were applied."
    )
    if fd.empty:
        st.success("No field-level differences among matched records.")
        return
    fields = sorted(fd["Source Field"].unique())
    chosen = st.multiselect("Field", options=fields, key="fd_filter_field")
    view = fd[fd["Source Field"].isin(chosen)] if chosen else fd
    st.dataframe(view, hide_index=True)
    csv_download("Field-Level Differences", view, "field_level_differences.csv")


def render_identity_reviews(df: pd.DataFrame, csv_download) -> None:
    st.markdown(
        "Rows with duplicate, missing, partially blank or ambiguous identifiers. Row numbers are "
        "positions in the prepared dataset (1 = first data row below the header)."
    )
    if df.empty:
        st.success("No identity issues detected.")
        return
    st.dataframe(df, hide_index=True)
    csv_download("Identity Reviews", df, "identity_reviews.csv")
