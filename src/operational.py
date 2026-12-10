"""
Operational exception classification ("Action Required" layer).

Interprets a DeltaResult with a configurable set of ExceptionRules and
produces an auditable Action Required register. The comparison engine is
not changed by this layer: every exception comes from results the engine
already produced (one-sided records, field differences, duplicate,
missing and partial identifiers, quarantined keys, parse warnings),
plus explicit required-field checks.

Design principles
-----------------
* Nothing is hardcoded to one organisation's column names. Rules name the
  fields they evaluate; default rule sets are generated from a field-role
  mapping (e.g. {"status": ["Emp Status"]}) that the analyst confirms.
* Rules describe *data* discrepancies only. Wording never infers
  termination, eligibility, clearance or access decisions from an
  unmatched record; it recommends verification.
* Names never establish identity. Name differences on records matched by
  identifier become a "Name Review"; identical names on *unmatched*
  records are surfaced for review but are never matched automatically.
* A record may have several exceptions. Totals distinguish exceptions
  from unique affected records.

See docs/OPERATIONAL_RECONCILIATION.md for the full data dictionary.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

import pandas as pd

from src.delta_engine import DeltaResult
from src.normalization import BLANK, build_composite_key, display_key, normalize_key_value

PRIORITIES = ("High", "Medium", "Low")
PROFILES = ("general", "operational")
DEFAULT_REVIEW_STATUS = "Unreviewed"

TRIGGERS = {
    "source_only":            "Record exists only in the Source dataset",
    "comparison_only":        "Record exists only in the Comparison dataset",
    "field_mismatch":         "A compared field differs on a matched record",
    "required_field_blank":   "A required field is blank",
    "duplicate_key":          "An identifier appears on more than one row",
    "missing_key":            "Every match-key field is blank",
    "partial_key":            "Some, but not all, composite-key fields are blank",
    "ambiguous_identity":     "Record excluded from matching because its identifier is ambiguous",
    "unmatched_name_overlap": "Unmatched records in both datasets share an identical name",
    "parse_issue":            "A value could not be parsed as the configured type",
}

# Conditions for field_mismatch rules
CONDITIONS = ("any", "both_present", "one_side_blank")
DATASETS = ("source", "comparison", "both")

REGISTER_COLUMNS = [
    "Exception ID",
    "Record Identifier",
    "Entity Name",
    "Exception Category",
    "Priority",
    "Dataset",
    "Source Field",
    "Source Value",
    "Comparison Field",
    "Comparison Value",
    "Why Action Is Required",
    "Recommended Follow-Up",
    "Review Status",
    "Reviewer Notes",
    "Rule ID",
    "Source Row",
    "Comparison Row",
    "Exception Key",
]

_IDENTITY_COL = "_identity"
_PRIORITY_ORDER = {p: i for i, p in enumerate(PRIORITIES)}


# ---------------------------------------------------------------------------
# Rule model
# ---------------------------------------------------------------------------

@dataclass
class ExceptionRule:
    """
    One configurable classification rule.

    rule_id            Stable identifier used in the register and review keys.
    category           Exception category shown to analysts.
    trigger            One of TRIGGERS.
    priority           'High' | 'Medium' | 'Low'.
    explanation        Why action may be required.
    recommended_action Suggested follow-up.
    source_fields      Source columns the rule evaluates (field_mismatch,
                       required_field_blank, unmatched_name_overlap).
    comparison_fields  Comparison columns the rule evaluates. For
                       field_mismatch, either list may match a difference.
                       A field_mismatch rule with both lists empty is a
                       catch-all for compared fields no other enabled
                       field_mismatch rule names.
    condition          field_mismatch only: 'any' | 'both_present' (both
                       values non-blank and different) | 'one_side_blank'.
    dataset            Side-specific triggers: 'source' | 'comparison' | 'both'.
    profiles           Profiles in which the rule applies.
    enabled            Disabled rules are kept in the configuration but skipped.
    """

    rule_id: str
    category: str
    trigger: str
    priority: str = "Medium"
    explanation: str = ""
    recommended_action: str = ""
    source_fields: List[str] = field(default_factory=list)
    comparison_fields: List[str] = field(default_factory=list)
    condition: str = "any"
    dataset: str = "both"
    profiles: List[str] = field(default_factory=lambda: ["operational"])
    enabled: bool = True

    def validate(self) -> None:
        if not self.rule_id:
            raise ValueError("Every exception rule needs a rule_id.")
        if self.trigger not in TRIGGERS:
            raise ValueError(f"Rule {self.rule_id}: unknown trigger {self.trigger!r}.")
        if self.priority not in PRIORITIES:
            raise ValueError(f"Rule {self.rule_id}: priority must be one of {PRIORITIES}.")
        if self.condition not in CONDITIONS:
            raise ValueError(f"Rule {self.rule_id}: condition must be one of {CONDITIONS}.")
        if self.dataset not in DATASETS:
            raise ValueError(f"Rule {self.rule_id}: dataset must be one of {DATASETS}.")
        bad = [p for p in self.profiles if p not in PROFILES]
        if bad:
            raise ValueError(f"Rule {self.rule_id}: unknown profile(s) {bad}.")
        if self.trigger in ("required_field_blank", "unmatched_name_overlap") \
                and not (self.source_fields or self.comparison_fields):
            raise ValueError(f"Rule {self.rule_id}: {self.trigger} needs at least one field.")

    @property
    def is_catch_all(self) -> bool:
        return self.trigger == "field_mismatch" and not self.source_fields and not self.comparison_fields


# ---------------------------------------------------------------------------
# Field roles and default rule sets
# ---------------------------------------------------------------------------

# role -> (category, priority, explanation, recommended action)
ROLE_RULES: Dict[str, Tuple[str, str, str, str]] = {
    "status": (
        "Employment Status Mismatch", "High",
        "The matched record carries conflicting status values in the two datasets.",
        "Confirm the authoritative status with the system of record and correct the other dataset.",
    ),
    "contract": (
        "Contract Assignment Mismatch", "High",
        "The contract or project assignment differs between the datasets.",
        "Verify the current contract assignment and update the outdated record.",
    ),
    "department": (
        "Department Mismatch", "Medium",
        "The department, division or organizational unit differs between the datasets.",
        "Confirm the current organizational assignment.",
    ),
    "supervisor": (
        "Supervisor Mismatch", "Medium",
        "The reporting relationship (supervisor or manager) differs between the datasets.",
        "Verify the supervisor assignment with the responsible organization.",
    ),
    "employment_type": (
        "Employment Type Mismatch", "Medium",
        "The employment type differs between the datasets after configured normalization and aliases.",
        "Confirm the employment type and align the value or add an approved alias.",
    ),
    "job_title": (
        "Job Title Mismatch", "Low",
        "The job title differs between the datasets.",
        "Confirm the current job title; add an alias if the values are equivalent.",
    ),
    "date": (
        "Effective Date Mismatch", "Medium",
        "A date or effective date differs between the datasets.",
        "Confirm the correct effective date with the system of record.",
    ),
    "name": (
        "Name Review", "Medium",
        "Name attributes differ on a record matched by its stable identifier. "
        "The identifier, not the name, established the match.",
        "Verify the name mapping (e.g. legal vs. preferred name) or update the relevant record.",
    ),
}

ROLE_LABELS = {
    "status": "Employment status",
    "contract": "Contract / project assignment",
    "department": "Department / division",
    "supervisor": "Supervisor / manager",
    "employment_type": "Employment type",
    "job_title": "Job title",
    "date": "Dates / effective dates",
    "name": "Employee / entity name",
}

# Keyword hints used only to *suggest* roles in the UI; the analyst confirms.
_ROLE_HINTS = {
    "status": ("status", "active", "employment state"),
    "contract": ("contract", "project", "task order", "assignment", "charge code"),
    "department": ("department", "dept", "division", "org", "unit", "cost center"),
    "supervisor": ("supervisor", "manager", "reports to", "reporting"),
    "employment_type": ("employment type", "emp type", "worker type", "fte", "type"),
    "job_title": ("title", "position", "job", "role"),
    "date": ("date", "effective", "start", "end", "hire"),
    "name": ("name",),
}


def suggest_field_roles(columns: Iterable[str]) -> Dict[str, List[str]]:
    """
    Suggest a role for each column from keyword hints (first match wins).

    Suggestions are heuristic and must be confirmed by the analyst; they
    never drive classification on their own.
    """
    out: Dict[str, List[str]] = {role: [] for role in ROLE_RULES}
    for col in columns:
        low = re.sub(r"[_\-]+", " ", str(col).lower())
        for role, hints in _ROLE_HINTS.items():
            if any(h in low for h in hints):
                out[role].append(col)
                break
    return {r: cols for r, cols in out.items() if cols}


def default_operational_rules(
    field_roles: Optional[Dict[str, List[str]]] = None,
    required_fields_a: Optional[List[str]] = None,
    required_fields_b: Optional[List[str]] = None,
) -> List[ExceptionRule]:
    """
    Build the default Operational rule set from a field-role mapping.

    field_roles maps a role (see ROLE_RULES) to Source column names. Roles
    with no columns generate no rule. Required fields generate a Missing
    Required Field rule.
    """
    field_roles = field_roles or {}
    P = ["operational"]
    rules: List[ExceptionRule] = [
        ExceptionRule(
            "OP-SRC-ONLY", "Source Only Record", "source_only", "High",
            "The record appears in the Source dataset but has no record with the same identifier "
            "in the Comparison dataset. An unmatched record alone does not establish a change in "
            "employment, assignment or access status.",
            "Verify whether the record should be associated with the Comparison system or assignment.",
            dataset="source", profiles=P,
        ),
        ExceptionRule(
            "OP-CMP-ONLY", "Comparison Dataset Only", "comparison_only", "High",
            "The record appears in the Comparison dataset but has no record with the same identifier "
            "in the Source dataset. This alone does not establish that the person has separated or "
            "should be removed.",
            "Verify the record's status and whether its continued association is expected.",
            dataset="comparison", profiles=P,
        ),
    ]

    status_cols = field_roles.get("status") or []
    if status_cols:
        cat, pri, why, act = ROLE_RULES["status"]
        rules.append(ExceptionRule("OP-STATUS", cat, "field_mismatch", pri, why, act,
                                   source_fields=list(status_cols), condition="both_present", profiles=P))
        rules.append(ExceptionRule(
            "OP-STATUS-MISSING", "Missing Employment Status", "field_mismatch", "Medium",
            "The status is populated in one dataset and blank in the other.",
            "Populate the missing status from the system of record.",
            source_fields=list(status_cols), condition="one_side_blank", profiles=P,
        ))

    for role in ("contract", "department", "supervisor", "employment_type", "job_title", "date", "name"):
        cols = field_roles.get(role) or []
        if not cols:
            continue
        cat, pri, why, act = ROLE_RULES[role]
        rules.append(ExceptionRule(f"OP-{role.upper().replace('_', '-')}", cat, "field_mismatch",
                                   pri, why, act, source_fields=list(cols), profiles=P))

    rules.append(ExceptionRule(
        "OP-OTHER-DIFF", "Other Field Difference", "field_mismatch", "Low",
        "A compared field without an assigned role differs between the datasets.",
        "Review the difference and confirm which value is current.",
        profiles=P,
    ))

    if required_fields_a or required_fields_b:
        rules.append(ExceptionRule(
            "OP-REQUIRED", "Missing Required Field", "required_field_blank", "Medium",
            "Required operational data is blank for this record.",
            "Review and complete the missing information in the relevant dataset.",
            source_fields=list(required_fields_a or []),
            comparison_fields=list(required_fields_b or []),
            profiles=P,
        ))

    rules += [
        ExceptionRule(
            "OP-DUP-ID", "Duplicate Employee Identifier", "duplicate_key", "High",
            "More than one row in the same dataset shares this identifier, so the record cannot be "
            "matched unambiguously.",
            "Resolve the duplicate or ambiguous records in the system of record.",
            profiles=P,
        ),
        ExceptionRule(
            "OP-AMBIGUOUS", "Excluded From Matching (Ambiguous Identifier)", "ambiguous_identity", "High",
            "Strict duplicate handling excluded this identifier from automatic matching because it "
            "is duplicated in at least one dataset. No comparison was performed for it.",
            "Resolve the duplicate identifier, then re-run the reconciliation.",
            profiles=P,
        ),
        ExceptionRule(
            "OP-MISSING-ID", "Missing Employee Identifier", "missing_key", "High",
            "The row has no identifier, so it could not be reconciled.",
            "Add the missing identifier in the source system and re-run the reconciliation.",
            profiles=P,
        ),
        ExceptionRule(
            "OP-PARTIAL-ID", "Incomplete Composite Identifier", "partial_key", "Medium",
            "Part of the composite identifier is blank. Matching on an incomplete key can pair the "
            "wrong records.",
            "Complete the missing identifier component(s).",
            profiles=P,
        ),
        ExceptionRule(
            "OP-DATA-PARSE", "Unparseable Value", "parse_issue", "Low",
            "A value could not be interpreted as the configured numeric or date type, so it was "
            "compared as text.",
            "Correct the value format or adjust the comparison rule.",
            profiles=P,
        ),
    ]

    name_cols = field_roles.get("name") or []
    if name_cols:
        rules.append(ExceptionRule(
            "OP-NAME-UNMATCHED", "Possible Identifier Discrepancy", "unmatched_name_overlap", "Medium",
            "A Source-only record and a Comparison-only record have identical names but different "
            "identifiers. They were NOT matched: identical names do not establish that the records "
            "describe the same person.",
            "Review both records manually. If they are the same person, correct the identifier at "
            "the source; do not merge on name alone.",
            source_fields=list(name_cols), profiles=P,
        ))
    return rules


def default_general_rules() -> List[ExceptionRule]:
    """Neutral rule set for the General profile (no workforce wording)."""
    G = ["general"]
    return [
        ExceptionRule("GEN-SRC-ONLY", "Source Only Record", "source_only", "Medium",
                      "The record has no counterpart in the Comparison dataset.",
                      "Confirm whether the record is expected to be absent.", dataset="source", profiles=G),
        ExceptionRule("GEN-CMP-ONLY", "Comparison Only Record", "comparison_only", "Medium",
                      "The record has no counterpart in the Source dataset.",
                      "Validate the record against the source of record.", dataset="comparison", profiles=G),
        ExceptionRule("GEN-DIFF", "Field Difference", "field_mismatch", "Medium",
                      "A compared field differs between matched records.",
                      "Confirm which value is correct.", profiles=G),
        ExceptionRule("GEN-DUP", "Duplicate Identifier", "duplicate_key", "High",
                      "More than one row shares this identifier.",
                      "Resolve the duplicate rows.", profiles=G),
        ExceptionRule("GEN-AMBIG", "Excluded From Matching (Ambiguous Identifier)", "ambiguous_identity", "High",
                      "The identifier is duplicated, so the record was not matched automatically.",
                      "Resolve the duplicate and re-run.", profiles=G),
        ExceptionRule("GEN-MISSING-ID", "Missing Identifier", "missing_key", "High",
                      "The row has no match key.", "Populate the identifier.", profiles=G),
        ExceptionRule("GEN-PARTIAL-ID", "Incomplete Composite Identifier", "partial_key", "Medium",
                      "Part of the composite key is blank.", "Complete the key.", profiles=G),
        ExceptionRule("GEN-PARSE", "Unparseable Value", "parse_issue", "Low",
                      "A value could not be parsed as the configured type.",
                      "Correct the value or the rule.", profiles=G),
    ]


# ---------------------------------------------------------------------------
# Rule (de)serialisation for UI editing and reporting
# ---------------------------------------------------------------------------

def rules_to_frame(rules: List[ExceptionRule]) -> pd.DataFrame:
    rows = []
    for r in rules:
        d = asdict(r)
        d["source_fields"] = ", ".join(r.source_fields)
        d["comparison_fields"] = ", ".join(r.comparison_fields)
        d["profiles"] = ", ".join(r.profiles)
        rows.append(d)
    cols = list(ExceptionRule.__dataclass_fields__.keys())
    return pd.DataFrame(rows, columns=cols)


def _split(v) -> List[str]:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return []
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v if str(x).strip()]
    return [p.strip() for p in str(v).split(",") if p.strip()]


def rules_from_frame(df: pd.DataFrame) -> List[ExceptionRule]:
    rules = []
    for rec in df.to_dict("records"):
        rule = ExceptionRule(
            rule_id=str(rec["rule_id"]).strip(),
            category=str(rec["category"]).strip(),
            trigger=str(rec["trigger"]).strip(),
            priority=str(rec.get("priority") or "Medium").strip(),
            explanation=str(rec.get("explanation") or ""),
            recommended_action=str(rec.get("recommended_action") or ""),
            source_fields=_split(rec.get("source_fields")),
            comparison_fields=_split(rec.get("comparison_fields")),
            condition=str(rec.get("condition") or "any").strip(),
            dataset=str(rec.get("dataset") or "both").strip(),
            profiles=_split(rec.get("profiles")) or ["operational"],
            enabled=bool(rec.get("enabled", True)),
        )
        rule.validate()
        rules.append(rule)
    return rules


# ---------------------------------------------------------------------------
# Result container
# ---------------------------------------------------------------------------

@dataclass
class OperationalResult:
    profile: str
    register: pd.DataFrame              # includes the internal _identity column
    category_summary: pd.DataFrame
    priority_summary: pd.DataFrame
    total_exceptions: int
    unique_records: int
    rules: List[ExceptionRule]
    field_roles: Dict[str, List[str]] = field(default_factory=dict)
    context_columns: List[str] = field(default_factory=list)

    def register_for_display(self) -> pd.DataFrame:
        return self.register.drop(columns=[_IDENTITY_COL], errors="ignore")


def count_unique_records(register: pd.DataFrame) -> int:
    """Unique affected records in a (possibly filtered) register."""
    if register.empty:
        return 0
    if _IDENTITY_COL in register.columns:
        return int(register[_IDENTITY_COL].nunique())
    return int(register["Record Identifier"].nunique())


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def _blank(v) -> bool:
    return normalize_key_value(v) == BLANK


def _clean(v) -> str:
    """Display form for names/context: blank-like tokens shown as ''."""
    return "" if _blank(v) else str(v)


def _orig(v) -> str:
    """Original value exactly as uploaded (only true null/NaN becomes '')."""
    if v is None:
        return ""
    try:
        if pd.isna(v):
            return ""
    except (TypeError, ValueError):
        pass
    return str(v)


def _blank_desc(v) -> str:
    """'(blank)', or the original token when it was treated as blank (e.g. 'N/A')."""
    raw = _orig(v)
    return "(blank)" if raw.strip() == "" else f"{raw} (treated as blank)"


class _Ctx:
    """Resolves column mappings, names, row numbers and context values."""

    def __init__(self, result: DeltaResult, field_roles: Dict[str, List[str]],
                 context_roles: Dict[str, str]):
        self.r = result
        self.map_ab = {}
        for rule in result.comparison_rules:
            self.map_ab.setdefault(rule.get("column_a"), rule.get("column_b"))
        self.name_a = list(field_roles.get("name") or [])
        self.name_b = [self.to_b(c) for c in self.name_a]
        self.context = {label: (col, self.to_b(col)) for label, col in context_roles.items()}

    def to_b(self, col_a: str) -> str:
        return self.map_ab.get(col_a, col_a)

    @staticmethod
    def _join(row, cols, prefix="") -> str:
        parts = [_clean(row.get(prefix + c)) for c in cols if (prefix + c) in row.index]
        return " ".join(p for p in parts if p).strip()

    def name_for(self, side: str, row, matched: bool = False) -> str:
        if matched:
            return self._join(row, self.name_a, "Source: ") or self._join(row, self.name_b, "Comparison: ")
        return self._join(row, self.name_a if side == "source" else self.name_b)

    def context_for(self, side: str, row, matched: bool = False) -> Dict[str, str]:
        out = {}
        for label, (ca, cb) in self.context.items():
            if matched:
                out[label] = _clean(row.get(f"Source: {ca}")) or _clean(row.get(f"Comparison: {cb}"))
            else:
                out[label] = _clean(row.get(ca if side == "source" else cb))
        return out


def classify_exceptions(
    result: DeltaResult,
    rules: Optional[List[ExceptionRule]] = None,
    profile: str = "operational",
    field_roles: Optional[Dict[str, List[str]]] = None,
    context_roles: Optional[Dict[str, str]] = None,
    review_statuses: Optional[Dict[str, str]] = None,
) -> OperationalResult:
    """
    Classify a DeltaResult into an Action Required register.

    rules           Rule set; defaults to default_operational_rules(field_roles)
                    or default_general_rules() for the 'general' profile.
    profile         Only enabled rules listing this profile are applied.
    field_roles     {role: [Source columns]}; 'name' columns supply Entity Name.
    context_roles   {label: Source column} copied onto every exception (e.g.
                    {"Department": "Dept"}) to support filtering. Comparison
                    columns are resolved through the field mapping.
    review_statuses {Exception Key: status} carried over from a previous
                    review; all other exceptions start as 'Unreviewed'.
    """
    if profile not in PROFILES:
        raise ValueError(f"Unknown profile {profile!r}; expected one of {PROFILES}.")
    field_roles = {k: list(v) for k, v in (field_roles or {}).items() if v}
    context_roles = dict(context_roles or {})
    if rules is None:
        rules = default_operational_rules(field_roles) if profile == "operational" else default_general_rules()
    seen_ids = set()
    for rule in rules:
        rule.validate()
        if rule.rule_id in seen_ids:
            raise ValueError(f"Duplicate rule_id {rule.rule_id!r}; rule IDs must be unique.")
        seen_ids.add(rule.rule_id)
    profile_rules = [r for r in rules if profile in r.profiles]
    active = [r for r in profile_rules if r.enabled]

    ctx = _Ctx(result, field_roles, context_roles)
    rn = result.row_numbers or {}
    records: List[dict] = []

    def emit(rule: ExceptionRule, identity: str, record_id: str, name: str, dataset: str,
             src_field="", src_val="", cmp_field="", cmp_val="", src_row="", cmp_row="",
             context: Optional[dict] = None, extra_why: str = ""):
        why = rule.explanation + (f" {extra_why}" if extra_why else "")
        records.append({
            _IDENTITY_COL: identity,
            "Record Identifier": record_id,
            "Entity Name": name,
            "Exception Category": rule.category,
            "Priority": rule.priority,
            "Dataset": dataset,
            "Source Field": src_field,
            "Source Value": src_val,
            "Comparison Field": cmp_field,
            "Comparison Value": cmp_val,
            "Why Action Is Required": why,
            "Recommended Follow-Up": rule.recommended_action,
            "Rule ID": rule.rule_id,
            "Source Row": src_row,
            "Comparison Row": cmp_row,
            **(context or {}),
        })

    key_a, key_b = result.key_cols_a, result.key_cols_b
    key_label_a, key_label_b = " + ".join(key_a), " + ".join(key_b)

    def identities(df: pd.DataFrame, cols: List[str], prefix: str = "") -> List[str]:
        if df.empty:
            return []
        tmp = pd.DataFrame({c: df[prefix + c].values for c in cols})
        return build_composite_key(tmp, cols).tolist()

    def rows_of(name: str, n: int) -> List:
        vals = rn.get(name)
        return list(vals) if vals is not None and len(vals) == n else [""] * n

    by_trigger: Dict[str, List[ExceptionRule]] = {}
    for rule in active:
        by_trigger.setdefault(rule.trigger, []).append(rule)

    # --- One-sided records --------------------------------------------------
    for trig, df, cols, side, rows_name, label in (
        ("source_only", result.only_in_a, key_a, "source", "only_in_a", key_label_a),
        ("comparison_only", result.only_in_b, key_b, "comparison", "only_in_b", key_label_b),
    ):
        if trig not in by_trigger or df.empty:
            continue
        ids = identities(df, cols)
        rows = rows_of(rows_name, len(df))
        for i, (_, row) in enumerate(df.iterrows()):
            rid = display_key([row[c] for c in cols])
            for rule in by_trigger[trig]:
                if side == "source":
                    emit(rule, ids[i], rid, ctx.name_for(side, row), "Source",
                         label, rid, key_label_b, "(no record with this identifier)",
                         src_row=rows[i], context=ctx.context_for(side, row))
                else:
                    emit(rule, ids[i], rid, ctx.name_for(side, row), "Comparison",
                         key_label_a, "(no record with this identifier)", label, rid,
                         cmp_row=rows[i], context=ctx.context_for(side, row))

    # --- Matched-record lookups ----------------------------------------------
    matched = result.matched
    matched_info: Dict[str, Tuple[str, pd.Series, object, object]] = {}
    display_to_identity: Dict[str, set] = {}
    if not matched.empty:
        m_ids = identities(matched, key_a, "Source: ")
        m_rows_a = rows_of("matched_a", len(matched))
        m_rows_b = rows_of("matched_b", len(matched))
        for i, (_, row) in enumerate(matched.iterrows()):
            rid = display_key([row[f"Source: {c}"] for c in key_a])
            matched_info[m_ids[i]] = (rid, row, m_rows_a[i], m_rows_b[i])
            display_to_identity.setdefault(rid, set()).add(m_ids[i])

    # --- Field mismatches ----------------------------------------------------
    fm_rules = by_trigger.get("field_mismatch", [])
    if fm_rules and not result.field_differences.empty:
        # Fields named by ANY field_mismatch rule in this profile, enabled or
        # not, are excluded from the catch-all: disabling a rule suppresses
        # its fields rather than re-routing them to "Other Field Difference".
        all_fm = [r for r in profile_rules if r.trigger == "field_mismatch" and not r.is_catch_all]
        named_a = {f for r in all_fm for f in r.source_fields}
        named_b = {f for r in all_fm for f in r.comparison_fields}
        for _, d in result.field_differences.iterrows():
            rid = d["Record Key"]
            ids = display_to_identity.get(rid, set())
            identity = next(iter(ids)) if len(ids) == 1 else f"display:{rid}"
            _, mrow, ra, rb = matched_info.get(identity, (rid, None, "", ""))
            ra = d.get("Source Row", ra) if "Source Row" in d.index else ra
            rb = d.get("Comparison Row", rb) if "Comparison Row" in d.index else rb
            a_val, b_val = d["Source Value (Compared As)"], d["Comparison Value (Compared As)"]
            a_blank, b_blank = a_val in ("", BLANK), b_val in ("", BLANK)
            for rule in fm_rules:
                if rule.is_catch_all:
                    applies = d["Source Field"] not in named_a and d["Comparison Field"] not in named_b
                else:
                    applies = d["Source Field"] in rule.source_fields or \
                        d["Comparison Field"] in rule.comparison_fields
                if not applies:
                    continue
                if rule.condition == "both_present" and (a_blank or b_blank):
                    continue
                if rule.condition == "one_side_blank" and a_blank == b_blank:
                    continue
                emit(rule, identity, rid,
                     ctx.name_for("source", mrow, matched=True) if mrow is not None else "",
                     "Both", d["Source Field"], _orig(d["Source Value (Original)"]),
                     d["Comparison Field"], _orig(d["Comparison Value (Original)"]),
                     src_row=ra, cmp_row=rb,
                     context=ctx.context_for("source", mrow, matched=True) if mrow is not None else None)

    # --- Required fields -----------------------------------------------------
    for rule in by_trigger.get("required_field_blank", []):
        checks = []  # (dataset label, df, prefix, fields, key cols, key prefix, side, rows a, rows b)
        if rule.dataset in ("source", "both") and rule.source_fields:
            checks.append(("source", result.only_in_a, "", rule.source_fields, key_a, "", "only_in_a"))
            checks.append(("source", matched, "Source: ", rule.source_fields, key_a, "Source: ", None))
        if rule.dataset in ("comparison", "both") and rule.comparison_fields:
            checks.append(("comparison", result.only_in_b, "", rule.comparison_fields, key_b, "", "only_in_b"))
            checks.append(("comparison", matched, "Comparison: ", rule.comparison_fields, key_a, "Source: ", None))
        for side, df, prefix, fields_, kcols, kprefix, rows_name in checks:
            if df.empty:
                continue
            ids = identities(df, kcols, kprefix)
            is_matched = rows_name is None
            if is_matched:
                rows_a = rows_of("matched_a", len(df))
                rows_b = rows_of("matched_b", len(df))
            else:
                rows_side = rows_of(rows_name, len(df))
            for i, (_, row) in enumerate(df.iterrows()):
                rid = display_key([row[kprefix + c] for c in kcols])
                for f in fields_:
                    col = prefix + f
                    if col not in df.columns or not _blank(row[col]):
                        continue
                    if is_matched:
                        sr, cr = rows_a[i], rows_b[i]
                    else:
                        sr, cr = (rows_side[i], "") if side == "source" else ("", rows_side[i])
                    label = "Source" if side == "source" else "Comparison"
                    desc = _blank_desc(row[col])
                    emit(rule, ids[i], rid, ctx.name_for(side, row, matched=is_matched), label,
                         f if side == "source" else "", desc if side == "source" else "",
                         f if side == "comparison" else "", desc if side == "comparison" else "",
                         src_row=sr, cmp_row=cr,
                         context=ctx.context_for(side, row, matched=is_matched))

    # --- Duplicate identifiers ----------------------------------------------
    for rule in by_trigger.get("duplicate_key", []):
        for side, df, cols, rows_name, label in (
            ("source", result.duplicates_a, key_a, "duplicates_a", key_label_a),
            ("comparison", result.duplicates_b, key_b, "duplicates_b", key_label_b),
        ):
            if rule.dataset not in (side, "both") or df.empty:
                continue
            ids = identities(df, cols)
            rows = rows_of(rows_name, len(df))
            groups: Dict[str, List[int]] = {}
            for i, k in enumerate(ids):
                groups.setdefault(k, []).append(i)
            for k, idxs in groups.items():
                first = df.iloc[idxs[0]]
                rid = display_key([first[c] for c in cols])
                row_list = ", ".join(str(rows[i]) for i in idxs if rows[i] != "")
                desc = f"{len(idxs)} rows share this identifier" + (f" (rows {row_list})" if row_list else "")
                note = ("Strict handling excluded this identifier from automatic matching."
                        if result.duplicate_policy == "quarantine" else
                        "Under 'keep first' handling only the first row was used for matching.")
                if side == "source":
                    emit(rule, k, rid, ctx.name_for(side, first), "Source", label, desc,
                         src_row=row_list, context=ctx.context_for(side, first), extra_why=note)
                else:
                    emit(rule, k, rid, ctx.name_for(side, first), "Comparison", "", "", label, desc,
                         cmp_row=row_list, context=ctx.context_for(side, first), extra_why=note)

    # --- Ambiguous (quarantined) counterpart records ------------------------
    # Under strict handling, a key duplicated in one dataset also removes its
    # (single) counterpart in the other dataset from matching. The duplicated
    # side is already reported by duplicate_key; this trigger reports only the
    # counterpart rows, so no record is reported twice for the same cause.
    for rule in by_trigger.get("ambiguous_identity", []):
        dup_ids_a = set(identities(result.duplicates_a, key_a)) if not result.duplicates_a.empty else set()
        dup_ids_b = set(identities(result.duplicates_b, key_b)) if not result.duplicates_b.empty else set()
        for side, df, cols, rows_name, own_dups, label, other in (
            ("source", result.quarantined_a, key_a, "quarantined_a", dup_ids_a, key_label_a, "Comparison"),
            ("comparison", result.quarantined_b, key_b, "quarantined_b", dup_ids_b, key_label_b, "Source"),
        ):
            if rule.dataset not in (side, "both") or df.empty:
                continue
            ids = identities(df, cols)
            rows = rows_of(rows_name, len(df))
            for i, (_, row) in enumerate(df.iterrows()):
                if ids[i] in own_dups:
                    continue
                rid = display_key([row[c] for c in cols])
                note = f"The identifier is duplicated in the {other} dataset."
                if side == "source":
                    emit(rule, ids[i], rid, ctx.name_for(side, row), "Source", label, rid,
                         src_row=rows[i], context=ctx.context_for(side, row), extra_why=note)
                else:
                    emit(rule, ids[i], rid, ctx.name_for(side, row), "Comparison", "", "", label, rid,
                         cmp_row=rows[i], context=ctx.context_for(side, row), extra_why=note)

    # --- Missing and partial identifiers ------------------------------------
    for trig, df_a, df_b, rn_a, rn_b in (
        ("missing_key", result.blank_keys_a, result.blank_keys_b, "blank_keys_a", "blank_keys_b"),
        ("partial_key", result.partial_keys_a, result.partial_keys_b, "partial_keys_a", "partial_keys_b"),
    ):
        for rule in by_trigger.get(trig, []):
            for side, df, cols, rows_name, label in (
                ("source", df_a, key_a, rn_a, key_label_a),
                ("comparison", df_b, key_b, rn_b, key_label_b),
            ):
                if rule.dataset not in (side, "both") or df.empty:
                    continue
                rows = rows_of(rows_name, len(df))
                if trig == "partial_key":
                    ids = identities(df, cols)
                for i, (_, row) in enumerate(df.iterrows()):
                    shown = display_key([row[c] for c in cols])
                    if trig == "missing_key":
                        # Partially blank keys excluded under the 'exclude' policy are
                        # also listed in blank_keys; they are reported once, by the
                        # partial_key trigger, so the same row is not reported twice.
                        if not all(_blank(row[c]) for c in cols):
                            continue
                        rid = f"(missing identifier) {side.title()} row {rows[i]}"
                        identity = f"missing:{side}:{rows[i] if rows[i] != '' else i}"
                    else:
                        rid, identity = shown, ids[i]
                    value = shown if trig == "partial_key" else "(blank)"
                    note = ""
                    if trig == "partial_key":
                        note = ("The record was excluded from matching."
                                if result.partial_key_policy == "exclude"
                                else "The record was matched on the populated key parts.")
                    if side == "source":
                        emit(rule, identity, rid, ctx.name_for(side, row), "Source", label, value,
                             src_row=rows[i], context=ctx.context_for(side, row), extra_why=note)
                    else:
                        emit(rule, identity, rid, ctx.name_for(side, row), "Comparison", "", "",
                             label, value, cmp_row=rows[i], context=ctx.context_for(side, row),
                             extra_why=note)

    # --- Identical names on unmatched records (review only) -----------------
    for rule in by_trigger.get("unmatched_name_overlap", []):
        cols_a = rule.source_fields
        cols_b = rule.comparison_fields or [ctx.to_b(c) for c in cols_a]
        oa, ob = result.only_in_a, result.only_in_b
        if oa.empty or ob.empty or not all(c in oa.columns for c in cols_a) \
                or not all(c in ob.columns for c in cols_b):
            continue

        def norm_name(row, cols):
            parts = [re.sub(r"\s+", " ", _clean(row[c]).strip()).casefold() for c in cols]
            return " ".join(p for p in parts if p)

        b_by_name: Dict[str, List[int]] = {}
        for j, (_, row) in enumerate(ob.iterrows()):
            n = norm_name(row, cols_b)
            if n:
                b_by_name.setdefault(n, []).append(j)
        ids_a, ids_b = identities(oa, key_a), identities(ob, key_b)
        rows_a, rows_b = rows_of("only_in_a", len(oa)), rows_of("only_in_b", len(ob))
        rid_a = [display_key([r[c] for c in key_a]) for _, r in oa.iterrows()]
        rid_b = [display_key([r[c] for c in key_b]) for _, r in ob.iterrows()]
        pairs_for_b: Dict[int, List[int]] = {}
        for i, (_, row) in enumerate(oa.iterrows()):
            n = norm_name(row, cols_a)
            js = b_by_name.get(n, []) if n else []
            if not js:
                continue
            for j in js:
                pairs_for_b.setdefault(j, []).append(i)
            # One exception per record; all same-name counterparts listed.
            emit(rule, ids_a[i], rid_a[i], " ".join(_clean(row[c]) for c in cols_a).strip(), "Both",
                 key_label_a, rid_a[i], key_label_b, ", ".join(rid_b[j] for j in js),
                 src_row=rows_a[i], cmp_row=", ".join(str(rows_b[j]) for j in js),
                 context=ctx.context_for("source", row))
        for j in sorted(pairs_for_b):
            brow, iis = ob.iloc[j], pairs_for_b[j]
            emit(rule, ids_b[j], rid_b[j], " ".join(_clean(brow[c]) for c in cols_b).strip(), "Both",
                 key_label_a, ", ".join(rid_a[i] for i in iis), key_label_b, rid_b[j],
                 src_row=", ".join(str(rows_a[i]) for i in iis), cmp_row=rows_b[j],
                 context=ctx.context_for("comparison", brow))

    # --- Parse warnings -----------------------------------------------------
    pi = result.compare_parse_issues
    for rule in by_trigger.get("parse_issue", []):
        if pi is None or pi.empty:
            continue
        for _, p in pi.iterrows():
            identity = p["key"]
            rid, mrow, ra, rb = matched_info.get(identity, (str(identity), None, "", ""))
            emit(rule, identity, rid,
                 ctx.name_for("source", mrow, matched=True) if mrow is not None else "", "Both",
                 p["column_a"], _orig(p["value_a"]), p["column_b"], _orig(p["value_b"]),
                 src_row=ra, cmp_row=rb, extra_why=str(p["issue"]),
                 context=ctx.context_for("source", mrow, matched=True) if mrow is not None else None)

    # --- Assemble register --------------------------------------------------
    context_cols = list(context_roles.keys())
    base_cols = REGISTER_COLUMNS[:3] + context_cols + REGISTER_COLUMNS[3:]
    if records:
        reg = pd.DataFrame(records)
        reg["_p"] = reg["Priority"].map(_PRIORITY_ORDER)
        reg = reg.sort_values(
            ["_p", "Exception Category", "Record Identifier", "Dataset", "Source Field", "Comparison Field"],
            kind="stable").drop(columns="_p").reset_index(drop=True)
        reg["Exception Key"] = (reg["Rule ID"] + "::" + reg["Record Identifier"].astype(str) + "::"
                                + reg["Dataset"] + "::"
                                + reg["Source Field"].astype(str) + "::" + reg["Comparison Field"].astype(str))
        # Safety net: identical keys (e.g. two rows with the same partially blank
        # key) get a deterministic occurrence suffix so every key is unique.
        occ = reg.groupby("Exception Key").cumcount()
        reg.loc[occ > 0, "Exception Key"] = reg["Exception Key"] + "::" + (occ + 1).astype(str)
        reviews = review_statuses or {}
        reg["Review Status"] = reg["Exception Key"].map(lambda k: reviews.get(k, DEFAULT_REVIEW_STATUS))
        reg["Reviewer Notes"] = ""
        reg["Exception ID"] = [f"EX-{i:05d}" for i in range(1, len(reg) + 1)]
        for c in context_cols:
            if c not in reg.columns:
                reg[c] = ""
        reg = reg[base_cols + [_IDENTITY_COL]]
        reg[context_cols] = reg[context_cols].fillna("")
    else:
        reg = pd.DataFrame(columns=base_cols + [_IDENTITY_COL])

    return OperationalResult(
        profile=profile,
        register=reg,
        category_summary=summarize_register(reg, ["Exception Category", "Priority"]),
        priority_summary=summarize_register(reg, ["Priority"]),
        total_exceptions=len(reg),
        unique_records=count_unique_records(reg),
        rules=rules,
        field_roles=field_roles,
        context_columns=context_cols,
    )


def summarize_register(reg: pd.DataFrame, by: List[str]) -> pd.DataFrame:
    """Exceptions and unique affected records grouped by the given columns."""
    cols = by + ["Exceptions", "Unique Records"]
    if reg.empty:
        return pd.DataFrame(columns=cols)
    ident = _IDENTITY_COL if _IDENTITY_COL in reg.columns else "Record Identifier"
    g = reg.groupby(by, sort=False).agg(
        Exceptions=("Exception ID", "size"), **{"Unique Records": (ident, "nunique")}
    ).reset_index()
    g["_p"] = g["Priority"].map(_PRIORITY_ORDER) if "Priority" in by else 0
    g = g.sort_values(["_p", "Exceptions"], ascending=[True, False], kind="stable")
    return g.drop(columns="_p").reset_index(drop=True)[cols]


# ---------------------------------------------------------------------------
# Column-mapping suggestions (UI convenience; always analyst-confirmed)
# ---------------------------------------------------------------------------

def _norm_col(c: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(c).lower())


def suggest_column_mapping(cols_a: Iterable[str], cols_b: Iterable[str]) -> Dict[str, str]:
    """
    Suggest {Source column: Comparison column} pairs.

    1. Columns whose names match ignoring case, spaces and punctuation.
    2. Remaining columns that are the *only* column on each side suggested
       for the same role (e.g. 'Department' and 'Division').
    Ambiguous candidates are left unmapped rather than guessed.
    """
    cols_a, cols_b = list(cols_a), list(cols_b)
    out: Dict[str, str] = {}
    by_norm_b: Dict[str, List[str]] = {}
    for c in cols_b:
        by_norm_b.setdefault(_norm_col(c), []).append(c)
    for c in cols_a:
        hits = by_norm_b.get(_norm_col(c), [])
        if len(hits) == 1 and hits[0] not in out.values():
            out[c] = hits[0]
    rest_a = [c for c in cols_a if c not in out]
    rest_b = [c for c in cols_b if c not in out.values()]
    roles_a, roles_b = suggest_field_roles(rest_a), suggest_field_roles(rest_b)
    for role, ca in roles_a.items():
        cb = roles_b.get(role, [])
        if len(ca) == 1 and len(cb) == 1:
            out[ca[0]] = cb[0]
    return out
