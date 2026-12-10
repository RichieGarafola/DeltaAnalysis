# Synthetic Active Roster Reconciliation Sample

`active_roster.csv` (Source) and `hr_system_extract.csv` (Comparison) demonstrate the **Operational Data** profile.

**All content is fictional.** Every name, employee ID, contract number (`CTR-DEMO-…`), department and supervisor was invented for this demo. None of it describes a real person, employer, client, contract, or government program.

The two files deliberately use **different column names** for the same attributes:

| Source (`active_roster.csv`) | Comparison (`hr_system_extract.csv`) | Suggested role |
|---|---|---|
| Employee ID | Emp_ID | *match key* |
| Employee Name | Full Name | Employee / entity name |
| Employment Status | Status | Employment status |
| Department | Division | Department / division |
| Contract Number | Contract | Contract / project assignment |
| Supervisor | Manager | Supervisor / manager |
| Job Title | Title | Job title |
| Employment Type | Worker Type | Employment type |
| Effective Date | Effective Dt | Dates / effective dates (type: date) |

## Recommended configuration

1. Upload `active_roster.csv` as the **Source Dataset** and `hr_system_extract.csv` as the **Comparison Dataset**. Choose **Operational Data**.
2. Step 3: keep the defaults.
3. Step 4: match key **Employee ID** ↔ **Emp_ID**. Keep the strict identity safeguards (the Operational default).
4. Step 5: the mapping table pre-fills every row shown above. Confirm it. Optionally tick **Required** for Employment Status, Department and Contract Number.
5. Comparison rules: keep **Ignore letter case** and **Collapse repeated internal spaces** on. Add aliases for all text fields: `FT` = `Full Time` and `PT` = `Part Time`.
6. Click **Run Delta Analysis**.

## What each record demonstrates

| Employee ID | Scenario | Expected result |
|---|---|---|
| E1001 | Identical except date format (`2025-01-06` vs `01/06/2025`) | Fully matched, no exception |
| E1002 | `active ` vs `Active`, `finance  ops` vs `Finance Ops`, `FT` vs `Full Time` | Fully matched under the text rules and aliases; no exception |
| E1003 | Contract `CTR-DEMO-001` → `CTR-DEMO-003` | Contract Assignment Mismatch |
| E1004 | Department `Field Services` → `Logistics` | Department Mismatch |
| E1005 | Status `Active` → `On Leave` | Employment Status Mismatch |
| E1006 | Supervisor `Morgan Vale` → `Riley Stone`; `PT` vs `Part Time` | Supervisor Mismatch (employment type equal via alias) |
| E1007 | Status blank in HR | Missing Employment Status (+ Missing Required Field if Status is required) |
| E1008 | Two roster rows (different departments) | Duplicate Employee Identifier; excluded from matching |
| E1009 | Roster only | Source Only Record |
| E1011 | `Kai Sutton` vs `Kai Sutton-Reed` | Name Review (matched by ID, not by name) |
| E1012 / E1212 | Same name, different IDs, each unmatched | Source Only + Comparison Dataset Only + Possible Identifier Discrepancy (**not** merged) |
| E1013 | Department blank in roster | Department Mismatch (+ Missing Required Field if Department is required) |
| E1014 | Contract blank in both; `Part Time` vs `PT` | No mismatch; Missing Required Field ×2 if Contract is required |
| E1015 | Status, contract and department all differ | Three exceptions for one record |
| E1016 | Two HR rows | Duplicate Employee Identifier; excluded from matching |
| E1210 | HR only | Comparison Dataset Only |
| (blank) | Roster row 16 (Lane Porter) and HR row 17 (Rowan Pike) have no ID | Missing Employee Identifier (one per dataset) |

## Expected results (recommended configuration, with the three required fields)

| Measure | Value |
|---|---|
| Source / Comparison records | 17 / 17 |
| Matched | 11 |
| Source Only / Comparison Only | 2 / 2 |
| Changed records | 8 |
| Duplicate rows (Source / Comparison) | 2 / 2 |
| Excluded as ambiguous (Source / Comparison rows) | 3 / 3 |
| Missing identifiers (Source / Comparison) | 1 / 1 |
| Total exceptions | 26 |
| Unique affected records | 17 |

These figures are asserted by `tests/test_operational_e2e.py`.

If you skip the aliases, E1002 and E1014 show Employment Type differences instead, which shows why the alias rules matter. With **Keep first occurrence** instead of strict handling, E1008 and E1016 are matched using their first rows (13 matched).
