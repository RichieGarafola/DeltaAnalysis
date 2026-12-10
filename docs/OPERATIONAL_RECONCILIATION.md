# Operational Data Reconciliation (v2.0)

This guide covers the **Operational Data** profile. It also covers the comparison rules and identity safeguards that v2.0 adds for all profiles. The [README](../README.md) covers installation and the General (financial) workflow.

Contents:

1. [How the two profiles coexist](#1-how-the-two-profiles-coexist)
2. [Architecture](#2-architecture)
3. [Comparison rules](#3-comparison-rules)
4. [Identity safeguards](#4-identity-safeguards)
5. [Action Required classification](#5-action-required-classification)
6. [Exception data dictionary](#6-exception-data-dictionary)
7. [Operational Excel workbook](#7-operational-excel-workbook)
8. [Security, privacy and deployment](#8-security-privacy-and-deployment)
9. [Known limitations](#9-known-limitations)

---

## 1. How the two profiles coexist

| | General (default) | Operational Data |
|---|---|---|
| Typical data | Invoices, payments, ledgers, any two extracts | Active rosters, HR extracts, contract or project assignments, org data, workforce snapshots |
| Field selection | Two positional multiselects (v1 behaviour) | One mapping table: Source field → Comparison field, type, role, required |
| Text defaults | Normalized, case-sensitive (v1) | Normalized, case-insensitive, internal spaces collapsed |
| Duplicate identifiers | Keep first occurrence (v1) | Strict: exclude from matching |
| Partially blank composite keys | Match on populated parts and flag | Strict: treat as missing identifier |
| Action Required register | No | Yes |
| Excel workbook | 11 standard sheets | 11 standard sheets + 5 operational sheets |

Every default can be changed in either profile. Both profiles use the same engine (`run_delta`). The Operational profile adds an interpretation layer (`classify_exceptions`) that reads the engine's results. It never alters them.

---

## 2. Architecture

```
upload ─► prepare (io_utils) ─► run_delta (delta_engine) ─► DeltaResult ─┬─► dashboard / tabs (app.py)
                                   │                                    ├─► export_to_excel (reporting)
                                   └─ compare_field_values (comparison) └─► classify_exceptions (operational)
                                                                              └─► OperationalResult
```

| Module | Responsibility |
|---|---|
| `src/normalization.py` | Key normalization, collision-proof composite keys, key completeness (`complete` / `partial` / `blank`), display identifiers |
| `src/comparison.py` | Type-aware value comparison: text (with configurable options), numeric, date |
| `src/delta_engine.py` | Bidirectional reconciliation → `DeltaResult`; duplicate and partial-key policies; field-difference ledger; row traceability |
| `src/operational.py` | `ExceptionRule` model, default rule sets, field-role and column-mapping suggestions, `classify_exceptions` → `OperationalResult` |
| `src/reporting.py` | Summary tables, Data Quality Flags, Identity Reviews, Excel export (standard + operational sheets) |
| `src/ui_operational.py` | Streamlit controls for the Operational profile and the v2 comparison settings |

All v2.0 additions to `DeltaResult` and `run_delta` are optional and have defaults. Callers written for v1.x get identical results.

---

## 3. Comparison rules

Each compared field pair has a rule:

```python
{"column_a": "Emp Type", "column_b": "Worker Type", "type": "text",
 "text_mode": "normalized", "case_insensitive": True,
 "collapse_whitespace": True, "aliases": {"FT": "Full Time"}}
```

### Field mapping

Source and Comparison columns are paired explicitly, so `Department` ↔ `Division` or `Employee ID` ↔ `Emp_ID` need no renaming. A rule that names a column that doesn't exist is rejected. Before v2.0, such a rule silently compared against an empty value.

### Text options

| Option | Default | Effect |
|---|---|---|
| `text_mode` | `normalized` | `normalized`: trim leading/trailing spaces; treat `""`, `nan`, `none`, `null`, `na`, `n/a`, `<na>` as blank; strip float artifacts (`1001.0` → `1001`). `exact`: compare as written. Only true null and `""` count as blank. |
| `case_insensitive` | `False` | Compare case-folded values. |
| `collapse_whitespace` | `False` | Replace runs of internal whitespace with one space. |
| `aliases` | none | `{variant: standard}` applied after the steps above. Aliases are one-step (not chained). The variant and the standard value are normalized with the same options. A variant mapped to two different standard values raises an error. |

The steps always run in the same order: blank handling → trimming → whitespace collapsing → case-folding → alias lookup. **Original values are preserved.** The Field-Level Differences table shows each original value next to the value that was compared.

In the UI, aliases can apply to all text fields or to a single field. Per-field aliases extend the global list and override it for the same variant.

### Numeric and date

These are unchanged from v1.x. Numeric comparison strips currency symbols, commas and parenthesised negatives, then applies one absolute tolerance. Date comparison parses ISO and US formats and uses `date_only` or `datetime_precision` mode.

---

## 4. Identity safeguards

1. **Stable identifiers, not names.** Records are matched only on the selected key columns. Names are compared as attributes and are never used to pair records.
2. **Collision-proof composite keys.** Key parts are escaped before joining, so `('A||B','C')` and `('A','B||C')` stay distinct. Ordinary keys encode exactly as in v1.x.
3. **Fully blank keys** (every key part blank) are missing identifiers and never match each other. *Changed in v2.0:* before v2.0, a multi-column key with every part blank was matched.
4. **Partially blank composite keys** are always detected and listed:
   - `flag` (General default): matched on the populated parts and flagged for review.
   - `exclude` (Operational default): treated as missing identifiers and not matched.
5. **Duplicate identifiers** are always listed:
   - `keep_first` (General default, v1 behaviour): the first row of each duplicated key is used for matching.
   - `quarantine` (Operational default): no identifier duplicated in *either* dataset is matched. Every affected row, including the single counterpart in the other dataset, is listed as *Ambiguous Identifier (excluded from matching)*.
6. **Nothing is silently discarded.** Every input row ends up in exactly one of: Matched, Source/Comparison Only, Missing Identifier, Quarantined, or (under `keep_first`) a non-first duplicate. The test suite asserts this accounting.
7. **Row traceability.** `DeltaResult.row_numbers` gives the 1-based position of each output row in the prepared dataset (1 = first data row under the header). These positions appear in the Action Required Register and Identity Reviews.
8. **No fuzzy matching.** When an unmatched Source record and an unmatched Comparison record have identical names, the *Possible Identifier Discrepancy* review is raised. The records are not merged.

---

## 5. Action Required classification

`classify_exceptions(result, rules, profile, field_roles, context_roles, review_statuses)` applies a list of `ExceptionRule`s to a `DeltaResult`.

### Rule fields

| Field | Meaning |
|---|---|
| `rule_id` | Stable ID used in the register and in the Exception Key |
| `category` | Exception category shown to analysts |
| `trigger` | What the rule evaluates (see below) |
| `priority` | `High`, `Medium` or `Low` |
| `explanation` | Why action may be required |
| `recommended_action` | Suggested follow-up |
| `source_fields` / `comparison_fields` | Fields the rule evaluates. A `field_mismatch` rule with neither list is a catch-all for compared fields that no other rule names. |
| `condition` | `field_mismatch` only: `any`, `both_present` (both values populated and different), `one_side_blank` |
| `dataset` | For side-specific triggers: `source`, `comparison`, `both` |
| `profiles` | Profiles the rule applies to (`general`, `operational`) |
| `enabled` | Disabled rules stay in the configuration but are skipped |

### Triggers

| Trigger | Fires when |
|---|---|
| `source_only` | A record exists only in the Source dataset |
| `comparison_only` | A record exists only in the Comparison dataset |
| `field_mismatch` | A compared field differs on a matched record (per `condition`) |
| `required_field_blank` | A required field is blank on a matched or one-sided record |
| `duplicate_key` | An identifier appears on more than one row of the same dataset (one exception per duplicate group) |
| `ambiguous_identity` | An identifier was quarantined under strict duplicate handling |
| `missing_key` | Every key part is blank (or a partial key excluded under `exclude`) |
| `partial_key` | Some, but not all, composite key parts are blank |
| `unmatched_name_overlap` | Unmatched Source and Comparison records share an identical normalized name (review only) |
| `parse_issue` | A value could not be parsed as the configured numeric or date type |

### Field roles

The default Operational rules are generated from a **field-role mapping** that the analyst confirms in the UI. Roles: `status`, `contract`, `department`, `supervisor`, `employment_type`, `job_title`, `date`, `name`. Role suggestions come from column-name keywords. They are suggestions only, and a role with no column generates no rule. No organization's column names or business rules are built in.

### Counting

A record can carry several exceptions (for example a status *and* a contract mismatch). The register reports **total exceptions** and **unique affected records** separately. Unique records are counted by normalized identifier, so the same person counts once across Source and Comparison. Each row with a fully blank identifier counts as its own record.

### Review status

Every exception starts as `Unreviewed`. An `Exception Key` (`rule_id::record::source field::comparison field`) is deterministic, so a reviewed status can be carried into a later run via `review_statuses={key: status}`.

---

## 6. Exception data dictionary

Default Operational rules. The categories, priorities and wording can all be edited in the UI ("Action Required rules").

| Rule ID | Category | Trigger / condition | Default priority | Why action may be required | Recommended follow-up |
|---|---|---|---|---|---|
| OP-SRC-ONLY | Source Only Record | `source_only` | High | In Source but no record with the same identifier in Comparison. An unmatched record alone does not establish a change in employment, assignment or access status. | Verify whether the record should be associated with the Comparison system or assignment. |
| OP-CMP-ONLY | Comparison Dataset Only | `comparison_only` | High | In Comparison but not in Source. This alone does not establish separation or that removal is required. | Verify the record's status and whether continued association is expected. |
| OP-STATUS | Employment Status Mismatch | `field_mismatch`, `both_present` on status fields | High | Conflicting status values. | Confirm the authoritative status with the system of record. |
| OP-STATUS-MISSING | Missing Employment Status | `field_mismatch`, `one_side_blank` on status fields | Medium | Status is populated in one dataset only. | Populate the missing status. |
| OP-CONTRACT | Contract Assignment Mismatch | `field_mismatch` on contract fields | High | Contract or project assignment differs. | Verify the current contract assignment. |
| OP-DEPARTMENT | Department Mismatch | `field_mismatch` on department fields | Medium | Department, division or organizational unit differs. | Confirm the organizational assignment. |
| OP-SUPERVISOR | Supervisor Mismatch | `field_mismatch` on supervisor fields | Medium | Reporting relationship differs. | Verify the supervisor assignment. |
| OP-EMPLOYMENT-TYPE | Employment Type Mismatch | `field_mismatch` on employment-type fields | Medium | Employment type differs after normalization and aliases. | Confirm the type, or add an approved alias. |
| OP-JOB-TITLE | Job Title Mismatch | `field_mismatch` on job-title fields | Low | Job title differs. | Confirm the title, or add an alias. |
| OP-DATE | Effective Date Mismatch | `field_mismatch` on date fields | Medium | A date or effective date differs. | Confirm the correct effective date. |
| OP-NAME | Name Review | `field_mismatch` on name fields | Medium | Name differs on a record matched by stable identifier. | Verify the name mapping (e.g. legal vs. preferred) or update the record. |
| OP-OTHER-DIFF | Other Field Difference | `field_mismatch`, catch-all | Low | A compared field without a role differs. | Confirm which value is current. |
| OP-REQUIRED | Missing Required Field | `required_field_blank` | Medium | Required operational data is blank. | Complete the missing information. |
| OP-DUP-ID | Duplicate Employee Identifier | `duplicate_key` | High | Several rows share the identifier. | Resolve the duplicate records. |
| OP-AMBIGUOUS | Excluded From Matching (Ambiguous Identifier) | `ambiguous_identity` | High | Strict handling excluded the identifier from matching. | Resolve the duplicate, then re-run. |
| OP-MISSING-ID | Missing Employee Identifier | `missing_key` | High | No identifier; the row could not be reconciled. | Add the identifier and re-run. |
| OP-PARTIAL-ID | Incomplete Composite Identifier | `partial_key` | Medium | Part of the composite identifier is blank. | Complete the identifier. |
| OP-DATA-PARSE | Unparseable Value | `parse_issue` | Low | Value could not be parsed as the configured type. | Correct the value or the rule. |
| OP-NAME-UNMATCHED | Possible Identifier Discrepancy | `unmatched_name_overlap` | Medium | Identical names on unmatched records with different identifiers. The records were **not** matched. | Review both manually; correct the identifier at source; do not merge on name alone. |

A neutral **General** rule set (`default_general_rules()`) is available through the API for callers that want a register without workforce wording.

### Register columns

`Exception ID`, `Record Identifier`, `Entity Name`, optional context columns (`Status`, `Department`, `Contract` when those roles are mapped), `Exception Category`, `Priority`, `Dataset`, `Source Field`, `Source Value`, `Comparison Field`, `Comparison Value`, `Why Action Is Required`, `Recommended Follow-Up`, `Review Status`, `Reviewer Notes`, `Rule ID`, `Source Row`, `Comparison Row`, `Exception Key`.

---

## 7. Operational Excel workbook

When the Operational profile is used, the export adds five sheets to the eleven standard ones:

| Sheet | Contents |
|---|---|
| Operational Summary | Notice, profile, record counts, total exceptions vs unique affected records, counts by priority and category. Every number is computed from the results. |
| Action Required Register | One row per exception (columns above); Review Status = Unreviewed |
| Field-Level Differences | One row per differing field: original and compared values on both sides |
| Identity Reviews | Duplicate, missing, partial and quarantined identifiers, with row numbers and handling |
| Exception Rules | The exact rule configuration applied |

Comparison Rules (standard sheet) also shows text options, aliases and field roles. Analysis Metadata records the profile, the identity policies, and the exception totals.

---

## 8. Security, privacy and deployment

DeltaAnalysis is a **reconciliation aid, not a secured HR information system**.

| Mode | Appropriate data | Requirements |
|---|---|---|
| **Public demo** (Streamlit Community Cloud) | Fictional or non-sensitive data only, such as the bundled `sample_data/` files | None. Open to anyone, no login. **Never upload real employee, HR, personnel-access, government or client records.** |
| **Local processing** (`streamlit run app.py` on your machine) | Datasets you are authorized to process on that machine | Your organization's data-handling policy; a managed device |
| **Organizational deployment** (future) | Authorized operational data | Authentication and authorization, TLS, retention and disposal controls, audit logging, a security assessment, and approval from data owners. Not provided by this repository. |

Application behaviour:

- Uploaded files are held in memory for the session (`st.session_state`) and are not written to disk or a database by the application.
- The application does not log record-level values. Exports are generated in memory and downloaded by the user, who is responsible for storing them appropriately.
- The register describes data discrepancies only. It does not determine termination, eligibility, clearance, access authorization, or any other personnel or compliance status. Every item needs human review against the authoritative system of record.

---

## 9. Known limitations

- **Exact identity only.** There is no fuzzy or probabilistic record matching, by design. Identical-name review is exact, after case and whitespace normalization.
- **Aliases are per run.** Alias lists and mappings are entered each session; saved configurations are not yet supported.
- **Rule editing scope.** In the UI you can edit category, priority, wording and enablement. Fields and triggers come from the field roles. Fully custom rules (for example a `field_mismatch` rule with a chosen condition) are available through the Python API.
- **Literal sentinel.** A key value spelled exactly `__BLANK__` is treated as a blank identifier.
- **Display identifiers** join key parts with ` | `. Counting and matching use the collision-proof internal key, not the display string.
- **Performance.** Field comparison runs row by row. With 50,000 matched rows and one compared field, a run takes about 10 seconds on a typical laptop, the same as v1.x. The large-file warnings still apply.
- **Row numbers** refer to the prepared dataset (after header and row preparation), not to raw spreadsheet line numbers.
