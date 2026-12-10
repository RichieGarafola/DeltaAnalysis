# Delta Analysis Tool

> Bidirectional dataset reconciliation for analysts. Generates auditable, briefing-ready comparison reports from two CSV or Excel files.

[![Tests](https://github.com/RichieGarafola/DeltaAnalysis/actions/workflows/tests.yml/badge.svg)](https://github.com/RichieGarafola/DeltaAnalysis/actions/workflows/tests.yml)

**[Live demo → deltaanalysis.streamlit.app](https://deltaanalysis.streamlit.app)**

> **Public demo: upload only synthetic or non-sensitive data.** The hosted demo is open to anyone and has no login. Files you upload are processed on third-party hosting (Streamlit Community Cloud). Use the bundled files in [`sample_data/`](sample_data/) or other non-confidential data. For confidential data, run the app locally (see [Installation](#installation)).

A Python + Streamlit application built for analysts who need to compare two versions of a dataset: financial reconciliation, invoice and payment matching, change tracking between reporting periods, and duplicate identifier checks. Upload a Source Dataset and a Comparison Dataset, define your match keys, and produce a complete delta analysis in seconds.

**New in 2.0: Financial & Operational Data Reconciliation.** An optional **Operational Data** profile reconciles categorical and text-heavy datasets such as an Active Roster vs. an HR system, a roster vs. a contract assignment report, or weekly workforce snapshots. It adds explicit field mapping between differently named columns, configurable text rules (case, whitespace, aliases such as `FT` = `Full Time`), strict identity safeguards, and a configurable **Action Required** register with its own Excel sheets. The General profile and its 11-tab workbook are unchanged. See [docs/OPERATIONAL_RECONCILIATION.md](docs/OPERATIONAL_RECONCILIATION.md) and the [CHANGELOG](CHANGELOG.md).

**New in 2.1: Direct table paste.** Paste a table copied from Excel or Google Sheets (or CSV text) into either dataset panel instead of uploading a file. Pasted and uploaded data run through the same pipeline and produce the same results. See [Paste a Table Instead of Uploading](#paste-a-table-instead-of-uploading).

> **Operational data and privacy.** DeltaAnalysis is a reconciliation aid, not a secured HR information system. **Never upload real employee, HR, personnel-access or other sensitive records to the public demo.** Process authorized operational data with a local installation. A secured organizational deployment would need authentication, access controls, retention controls and a security assessment; see [Security, privacy and deployment](docs/OPERATIONAL_RECONCILIATION.md#8-security-privacy-and-deployment).

---

## Try It in Two Minutes (Synthetic Sample Data)

1. Download the two synthetic invoice-register files: [`sample_a.csv`](https://raw.githubusercontent.com/RichieGarafola/DeltaAnalysis/main/sample_data/sample_a.csv) and [`sample_b.csv`](https://raw.githubusercontent.com/RichieGarafola/DeltaAnalysis/main/sample_data/sample_b.csv). All vendors, reviewers, and amounts are invented.
2. Open the [live demo](https://deltaanalysis.streamlit.app) (or run it locally). Upload `sample_a.csv` as the **Source Dataset** and `sample_b.csv` as the **Comparison Dataset**.
3. **Step 3 (Prepare Headers and Rows):** keep the defaults (header row 1).
4. **Step 4 (Match Keys):** select `InvoiceID` for both datasets.
5. **Step 5 (Fields to Compare):** keep only `InvoiceAmount`, `Status`, and `Reviewer` on both sides.
6. Click **Run Delta Analysis**. The dashboard should show:

| Source Records | Comparison Records | Source Only | Comparison Only | Matched | Changed | Source Duplicate Keys | Source Missing Keys |
|---|---|---|---|---|---|---|---|
| 11 | 10 | 2 | 3 | 7 | 4 | 2 | 1 |

7. Open the **Changed Records** tab to see before/after values. Then click **Download Excel Report** for the 11-tab workbook.

**Operational walkthrough:** upload [`active_roster.csv`](sample_data/active_roster.csv) and [`hr_system_extract.csv`](sample_data/hr_system_extract.csv) (fictional), choose **Operational Data**, and follow [`sample_data/OPERATIONAL_SAMPLE.md`](sample_data/OPERATIONAL_SAMPLE.md). That guide includes the configuration and the expected results.

### Screenshots

All screenshots were captured from the live demo using the bundled synthetic files above.

| Upload and prepare | Match keys and comparison fields |
|---|---|
| ![Upload sample_a.csv and sample_b.csv, then review header preparation](docs/screenshots/01_upload_and_prepare.png) | ![InvoiceID selected as the match key; InvoiceAmount, Status, Reviewer selected for comparison](docs/screenshots/02_match_keys_and_fields.png) |
| **Results dashboard** | **Changed records** |
| ![KPI cards, reconciliation summary chart, and match coverage donut](docs/screenshots/03_results_dashboard.png) | ![Changed Records tab showing Source vs Comparison values for four invoices](docs/screenshots/04_changed_records.png) |

---

## Business Use Cases

Finance and operations workflows routinely generate two versions of the same dataset: last week's extract vs. this week's, a vendor-submitted file vs. the internally recorded one, a source system pull vs. a downstream database snapshot. Identifying *what changed*, *what's missing*, and *what's new* is a recurring, error-prone manual process. This tool automates that reconciliation with a reproducible, audit-traceable, briefing-ready output.

Typical scenarios:

- **Invoice and payment reconciliation:** match records by invoice number; flag amount or status changes
- **Period-over-period change tracking:** compare weekly or monthly extracts; surface new, missing, and changed records
- **Duplicate submission review:** identify records where the same identifier appears multiple times in the same file
- **Operational reporting:** produce a leadership-ready delta between two reporting periods
- **Audit support:** every result category is traceable to its source rows; the Excel export is self-contained and shareable with reviewers and auditors
- **Workforce and organizational reconciliation (Operational profile):** Active Roster vs. HR system, roster vs. contract assignment report, HR system vs. personnel access roster, roster vs. organizational assignment data, and weekly or monthly snapshot comparisons. Discrepancies are classified into reviewable exceptions. The tool never infers termination, eligibility or access decisions.

---

## Key Features

| Feature | Detail |
|---|---|
| Bidirectional comparison | Six result categories: Source Only, Comparison Only, Matched, Changed Records, Duplicate Keys, Data Quality Flags |
| Data preparation workflow | User-controlled header row selection, row trimming above/below, and blank row removal before reconciliation |
| Multi-sheet Excel support | Sheet selector appears automatically when an uploaded file contains multiple worksheets |
| Numeric tolerance | Strips currency symbols ($, £, €), commas, and parenthesised negatives; one absolute tolerance value applies to all fields selected as numeric |
| Date-aware comparison | Parses ISO and US date formats; `date_only` mode ignores time; `datetime_precision` mode preserves time (one mode applies to all fields selected as dates; there is no date tolerance window) |
| Large-file safeguards | Warning banner at 100,000 rows; confirmation gate at 500,000 rows; table previews capped at 1,000 rows |
| Executive Summary | Auto-generated plain-English briefing narrative (every number is derived from the actual results) |
| 11-tab Excel workbook | Audit-ready export with metadata, comparison rules, delta counts, and per-category data tabs |
| Analysis profiles (v2.0) | **General** (v1 workflow) or **Operational Data** (field-role mapping, strict identity defaults, Action Required register) |
| Field mapping (v2.0) | Compare differently named columns (`Department` ↔ `Division`), with analyst-confirmed suggestions |
| Configurable text rules (v2.0) | Exact or normalized, ignore case, collapse internal spaces, value aliases; original values are preserved next to compared values |
| Identity safeguards (v2.0) | Collision-proof composite keys, partially blank key detection, strict duplicate quarantine, row-number traceability; names never drive matching |
| Action Required register (v2.0) | Configurable rules (fields, trigger, category, priority, explanation, follow-up, profile); total exceptions vs unique records; filters by category, priority, status, department, contract |
| Operational workbook (v2.0) | 5 extra tabs: Operational Summary, Action Required Register, Field-Level Differences, Identity Reviews, Exception Rules |
| Paste table input | Paste tables copied from Excel or Google Sheets (tab-separated) or CSV text, for either or both datasets; strict parsing; partial-coverage disclosure |
| 490-test suite | Covers normalization, comparison logic, I/O utilities, data preparation, reporting, operational classification, identity safeguards, Streamlit smoke tests, and end-to-end scenarios |

---

## Installation

### 1. Clone the repository

```bash
git clone https://github.com/RichieGarafola/DeltaAnalysis.git
cd DeltaAnalysis
```

### 2. Create a virtual environment

```bash
python -m venv .venv

# Windows
.venv\Scripts\activate

# macOS / Linux
source .venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

**Core dependencies:** `streamlit`, `pandas`, `openpyxl`, `xlrd`, `plotly`, `pytest`, `pytest-cov`

---

## Usage

```bash
streamlit run app.py
```

Opens at `http://localhost:8501`. No configuration file required.

**Workflow:**

1. Provide the **Source Dataset** and **Comparison Dataset**. For each one, either **upload** a CSV or Excel file or **paste a table** copied from Excel, Google Sheets or another tabular source (see [Paste a Table Instead of Uploading](#paste-a-table-instead-of-uploading)). You can mix the two methods.
2. Select the worksheet (if an uploaded file contains multiple sheets)
3. Prepare headers and rows (select the header row, trim title/footer rows, drop blank rows)
4. Select the **match key column(s)** from each dataset (these uniquely identify each record, e.g., Invoice ID, Account Number)
5. Select **comparison fields** to diff across matched records (e.g., amount, status, date)
6. Click **Run Delta Analysis**
7. Review results in the interactive dashboard; download per-category CSVs or the full Excel report

### Paste a Table Instead of Uploading

For each dataset, choose **Paste table** instead of **Upload CSV / Excel**:

1. In Excel or Google Sheets, select the cells **including the header row** and copy them (Ctrl+C / Cmd+C).
2. Paste into the dataset's text box. Keep the format **Tab-separated** (this is what spreadsheets put on the clipboard). Choose **CSV** only for comma-separated text, such as the contents of a `.csv` file.
3. Choose what the paste contains: **Partial selection** (the default) or **Complete dataset**.
4. Check the preview (row and column counts, headers, sample records). Then continue with Step 3 exactly as for an uploaded file.

All four combinations work: upload/upload, upload/paste, paste/upload, and paste/paste. A pasted table is parsed into the same raw table an uploaded file produces, so header preparation, matching, identity safeguards, Operational classification, and every export behave identically. The tests confirm that equivalent records give identical results and workbooks whichever way they are supplied.

| Behaviour | Detail |
|---|---|
| Values kept as source strings | Leading zeros (`000101`), dates as written (`1/6/2025`), spaces and empty cells are preserved; nothing is converted |
| Robust parsing | Quoted cells may contain tabs, commas, doubled quotes and line breaks, exactly as Excel and Google Sheets copy them |
| Rejected, never guessed | Rows with a different number of cells, an unclosed quote, or text that looks like the other format stop with a message naming the line. Columns are never shifted. |
| Limits | 50,000 rows, 500 columns, 5,000,000 characters per paste; save and upload larger data |
| Coverage disclosure | A **partial** paste is flagged on the dashboard, in the Executive Summary (*Data Coverage*), in Analysis Metadata, and in the Operational Summary. Records missing from a partial paste show up as one-sided results, which does **not** mean they are missing from the underlying system. |
| Privacy | Pasted text stays in the browser session's memory; it is not written to disk, cached or logged. Use **Clear pasted table** to remove it. The public demo rules still apply: paste only synthetic or non-sensitive data there. |

Try it with the fictional files in [`sample_data/paste_example/`](sample_data/paste_example/).

---

## Comparison Modes

### Text (default)
All fields default to exact text comparison after whitespace normalization. Leading and trailing spaces are trimmed. Case and internal spacing are significant unless the v2.0 text options below are enabled.

### Text options (v2.0)
Set under **Advanced Comparison Settings** (General) or **Comparison rules** (Operational): **Exact** mode (compare verbatim), **Ignore letter case**, **Collapse repeated internal spaces**, and **Value aliases** (for all text fields or one field, e.g. `FT` = `Full Time`). Steps run in a fixed order. In the General profile all options are off by default, so v1 results are unchanged. Details: [Comparison rules](docs/OPERATIONAL_RECONCILIATION.md#3-comparison-rules).

### Numeric
Strips currency symbols (`$`, `£`, `€`, `¥`), commas, and parenthesised negatives `(1,500.00)` before comparing. A single absolute tolerance (set once under **Advanced Comparison Settings** and applied to every field selected as numeric) allows small rounding differences to be treated as equal. The default of `0.00` requires an exact match.

### Date: `date_only`
Parses both ISO (`YYYY-MM-DD`) and US (`MM/DD/YYYY`) formats, then compares calendar date only. The time component is ignored; `2024-01-15 08:30` and `01/15/2024 23:59` are treated as equal.

### Date: `datetime_precision`
Same format parsing as `date_only`, but time is included in the comparison. `2024-01-15 08:30` and `2024-01-15 14:00` are treated as different.

---

## Data Preparation Workflow

Many system exports include title rows, report metadata, or footer totals above or below the actual data. The Data Preparation step (Step 3 in the 6-step workflow) lets you identify the correct header row and discard non-data rows before reconciliation begins.

### Example

A file exported from a reporting system might look like this:

| Row | Content |
|---|---|
| 1 | Monthly Reconciliation Report |
| 2 | Exported: 2025-06-01 |
| 3 | (blank) |
| 4 | CaseID, Status, Amount |
| 5 | 1001, Open, 500 |
| 6 | 1002, Closed, 750 |
| 7 | Total, , 1250 |

The correct preparation settings for this file:

- **Header Row:** 4 (the row containing column names, displayed 1-based in the UI)
- **Drop rows above header:** Yes (removes rows 1-3 before processing)
- **Drop fully blank rows:** Yes (removes the blank row if any exist after the header)
- **End Row:** 6 (stops before the "Total" footer row; displayed 1-based)

After preparation, the dataset contains two records with columns CaseID, Status, and Amount. The preparation summary is written to the Analysis Metadata tab of the exported Excel workbook so the selection is auditable.

### Preparation Controls

| Control | Default | Description |
|---|---|---|
| Header Row | 1 | The 1-based row number containing column names |
| Drop rows above header | Yes | Removes all rows above the selected header row |
| Drop fully blank rows | Yes | Removes rows where every cell is empty |
| End Row | (none) | The last data row to include; rows after this row are excluded |

### Blank and Duplicate Header Handling

If a column header is blank, it is renamed `Unnamed_1`, `Unnamed_2`, etc. If the same header appears more than once, duplicates are renamed `ColumnName_2`, `ColumnName_3`, etc. Both are reported as warnings and counted in the preparation summary.

---

## Report Outputs

### Interactive Dashboard
- **10 KPI cards:** Source/Comparison record totals, Source Only, Comparison Only, Matched Records, Changed Records, Source/Comparison Duplicate Keys, Source/Comparison Missing Keys
- **3 Plotly charts:** Reconciliation Summary bar chart, Match Coverage donut, Field-Level Differences frequency
- **8 tabbed result tables:** each with a per-category CSV download
- **Operational profile adds:** Action Required metrics (total exceptions, unique affected records, high priority, categories) and three tabs: **Action Required** (filterable register with a chart), **Field-Level Differences** (original vs compared values), and **Identity Reviews**

### Excel Workbook (11 tabs)

| Tab | Contents |
|---|---|
| Executive Summary | Auto-generated plain-English narrative with six labelled sections |
| Analysis Metadata | Dataset names, sheet tabs, record counts, match key fields, timestamp |
| Comparison Rules | Per-field comparison type, tolerance value, and date precision setting |
| Delta Counts | Flat count table suitable for pivot tables and downstream reporting |
| Source Only Records | Records present in the Source Dataset but absent from the Comparison Dataset |
| Comparison Only Records | Records present in the Comparison Dataset but absent from the Source Dataset |
| Matched Records | Side-by-side view of all matched records (columns prefixed `Source:` / `Comparison:`) |
| Changed Records | Before/after values for every field-level difference |
| Source Duplicate Keys | Rows sharing a match key with another row in the Source Dataset |
| Comparison Duplicate Keys | Rows sharing a match key with another row in the Comparison Dataset |
| Data Quality Flags | Rows with blank match keys, plus (v2.0) partially blank composite keys and identifiers excluded as ambiguous |

v2.0 adds rows and columns to these tabs only when they are relevant: identity policies in Analysis Metadata, text options and aliases in Comparison Rules, and partial-key and quarantine counts in Delta Counts. The tab structure is unchanged.

### Operational Workbook (11 + 5 tabs)

With the Operational Data profile, the export adds **Operational Summary**, **Action Required Register**, **Field-Level Differences**, **Identity Reviews**, and **Exception Rules**. The Action Required Register includes a record identifier, an entity name, the category, source and comparison fields and values, why action is required, the recommended follow-up, the priority, and a Review Status (initially `Unreviewed`). See the [exception data dictionary](docs/OPERATIONAL_RECONCILIATION.md#6-exception-data-dictionary).

---

## Sample Data

Three scenarios are included to demonstrate the tool without uploading real data. All values are fictional.

### Operational: Active Roster vs. HR System (`active_roster.csv` / `hr_system_extract.csv`)

Seventeen records per file with differently named columns. They cover fully matched records, formatting-only differences resolved by text rules and aliases, contract, department, status and supervisor changes, missing statuses, duplicate and missing identifiers, a name review, and same-name records with different IDs. The configuration and expected results are in [`sample_data/OPERATIONAL_SAMPLE.md`](sample_data/OPERATIONAL_SAMPLE.md).

### Minimal demo (`file_a.csv` / `file_b.csv`)

Exercises every delta category in a small, purpose-built dataset.

```
sample_data/file_a.csv  - 6 rows (1 matched-unchanged, 1 matched-changed,
                           1 source-only, 1 duplicate key pair, 1 blank key)
sample_data/file_b.csv  - 4 rows (corresponding comparison data)
```

Recommended settings:
- Match key: `InvoiceID` (both datasets)
- Comparison fields: `Status`, `Amount` (both datasets)

Expected results:

| Category | Count |
|---|---|
| Source Only Records | 1 (INV-003) |
| Comparison Only Records | 1 (INV-005) |
| Matched Records | 3 (INV-001, INV-002, INV-004) |
| Changed Records | 1 (INV-002, Status and Amount changed) |
| Source Duplicate Keys | 2 (both INV-004 rows flagged) |
| Data Quality Flags | 1 (blank key row) |

### Invoice register dataset (`sample_a.csv` / `sample_b.csv`)

Two snapshots of a synthetic accounts-payable invoice register (all vendors, reviewers, and
amounts are invented for demonstration).

```
sample_data/sample_a.csv  - 11-row source (includes 1 duplicate, 1 blank key)
sample_data/sample_b.csv  - 10-row comparison (changed fields, new entries)
```

Recommended settings:
- Match key: `InvoiceID` (both datasets)
- Comparison fields: `InvoiceAmount`, `Status`, `Reviewer` (both datasets)

Expected results:

| Category | Count |
|---|---|
| Source Only Records | 2 (INV-24007, INV-24008) |
| Comparison Only Records | 3 (INV-24010, INV-24011, INV-24012) |
| Matched Records | 7 |
| Changed Records | 4 (INV-24002, INV-24004, INV-24005, INV-24009) |
| Source Duplicate Keys | 2 (both INV-24008 rows flagged) |
| Data Quality Flags | 1 (blank key row) |

---

## Running the Tests

```bash
pytest tests/ -v
```

Expected: **490 tests passing** across fifteen test modules. The 266 v1.x tests are unchanged and still pass.

With coverage:

```bash
pytest tests/ --cov=src --cov-report=term-missing
```

---

## Project Structure

```
DeltaAnalysis/
├── app.py                          # Streamlit UI - main entry point
├── requirements.txt
├── README.md
├── .gitignore
├── .github/
│   └── workflows/
│       └── tests.yml               # CI: runs pytest on push and pull_request
├── src/
│   ├── __init__.py
│   ├── normalization.py            # Key cleaning: trim, fix "1234.0" artifacts, handle nulls
│   ├── io_utils.py                 # File I/O, raw read, data preparation, sheet names
│   ├── comparison.py               # Type-aware field comparison (numeric, date, text)
│   ├── delta_engine.py             # Core comparison engine → DeltaResult dataclass
│   ├── operational.py              # v2.0 exception rules and Action Required classification
│   ├── ui_operational.py           # v2.0 Streamlit controls for the Operational profile
│   ├── paste_input.py              # Pasted-table parser (TSV / CSV) -> same raw table as uploads
│   ├── ui_input.py                 # Upload / Paste selector for each dataset
│   └── reporting.py                # 11-tab Excel export (+5 operational tabs) with Executive Summary
├── tests/
│   ├── __init__.py
│   ├── test_normalization.py       # 21 unit tests - key normalization
│   ├── test_delta_engine.py        # 26 unit tests - comparison categories and validation
│   ├── test_comparison.py          # 47 unit tests - numeric, date, and field-level comparison
│   ├── test_io_utils.py            # 20 unit tests - file parsing, sheet selection, size checks
│   ├── test_prepare_dataframe.py   # 35 unit tests - raw read, prepare_dataframe, report metadata
│   ├── test_data_preparation.py    # 41 unit tests - v1.2 data preparation workflow
│   ├── test_reporting.py           # 40 unit tests - summary and change-frequency tables, Excel export
│   ├── test_e2e_validation.py      # 36 integration tests - full workbook and scenario coverage
│   ├── test_text_rules.py          # 30 tests - case, whitespace, aliases, exact mode, field mapping
│   ├── test_identity_safeguards.py # 46 tests - key collisions, blank/partial keys, quarantine property tests, sentinel
│   ├── test_operational.py         # 41 tests - exception classification, rule interactions, determinism
│   ├── test_operational_e2e.py     # 25 tests - synthetic roster reconciliation, workbook consistency, traceability
│   ├── test_reporting_v2.py        # 11 tests - v2.0 report additions, formula-injection guard
│   ├── test_paste_input.py         # 58 tests - paste parsing, rejections, upload/paste equivalence, privacy
│   └── test_app_smoke.py           # 13 Streamlit AppTest tests, including paste end-to-end
├── docs/
│   └── OPERATIONAL_RECONCILIATION.md  # v2.0 architecture, rules, data dictionary, deployment
└── sample_data/
    ├── file_a.csv                  # Minimal demo - one of each delta category
    ├── file_b.csv                  # Minimal demo - comparison side
    ├── sample_a.csv                # Invoice register dataset (11-row source)
    ├── sample_b.csv                # Invoice register dataset (10-row comparison)
    ├── active_roster.csv           # Operational demo - fictional Active Roster (Source)
    ├── hr_system_extract.csv       # Operational demo - fictional HR System Extract (Comparison)
    ├── OPERATIONAL_SAMPLE.md       # Operational demo guide and expected results
    └── paste_example/              # Fictional tab-separated tables for the paste workflow
```

---

## Architecture Overview

**`DeltaResult` dataclass** is the central output container. `run_delta()` accepts two DataFrames and produces a fully populated `DeltaResult` in a single call (no intermediate state, no side effects). Every downstream consumer (the UI, the Excel exporter, the test suite) works exclusively from this object.

**All data is read as strings.** This prevents silent type coercion, a common source of false mismatches when Excel stores numeric IDs (e.g., `1001` read as `1001.0`). Numeric and date parsing is performed explicitly only when the user selects a typed comparison field.

**Upgrading from v1.x:** single-column keys give identical results. Multi-column keys that were entirely blank, or whose values contain `|`, can produce different (corrected) results. See [Upgrade notes](docs/OPERATIONAL_RECONCILIATION.md#10-upgrade-notes-impact-on-historical-results).

**Composite key support.** Multiple match key columns are joined with a `||` separator into a single match key. Since v2.0, each part is escaped first, so `('A||B','C')` and `('A','B||C')` cannot collide. Ordinary keys encode exactly as before.

**Blank keys are quarantined, not silently dropped.** Rows with null or empty key values are captured in the Data Quality Flags category so analysts see exactly what was excluded and why, a requirement for audit-traceable outputs. Since v2.0, a composite key whose parts are *all* blank is also treated as missing. Before 2.0, such keys could match each other. Partially blank composite keys are detected and either flagged or excluded.

**Duplicates use first-occurrence for matching by default.** All duplicate rows are surfaced in the Source/Comparison Duplicate Keys tabs. Under the default `keep_first` policy, only the first occurrence participates in matching. The strict `quarantine` policy (the Operational default) matches no duplicated identifier and lists every affected row for review.

**An interpretation layer, not a second engine.** The Operational profile's `classify_exceptions()` reads a finished `DeltaResult` and applies configurable `ExceptionRule`s. Financial and operational reconciliation share one engine and one set of results. See [docs/OPERATIONAL_RECONCILIATION.md](docs/OPERATIONAL_RECONCILIATION.md#2-architecture).

---

## Design Decisions

**Type-grouped Advanced Comparison Settings.** Rather than creating per-field widgets (which becomes unusable at 20+ fields), the UI groups fields by type: one multiselect for numeric fields, one for date fields, shared tolerance and date-mode inputs. This scales to arbitrarily wide datasets.

**`comparison_rules` backward compatibility.** When no rules are provided, the engine defaults to text comparison for all fields, identical behavior to v1.0. Existing integrations and tests continue to work without modification.

**Executive Summary is fully data-driven.** Every statistic in the narrative is interpolated directly from `DeltaResult` at export time. Analysts do not need to edit the narrative before sharing it with leadership.

---

## CI/CD

A GitHub Actions workflow (`.github/workflows/tests.yml`) runs the full test suite on every push and pull request. The build fails if any test fails. All fifteen test modules are included in the CI run, including the Streamlit AppTest smoke tests.

A separate **startup smoke** job (`.github/scripts/startup_smoke.py`) builds a clean virtual environment on Python 3.12 and 3.13, with no pip cache and the newest dependency versions `requirements.txt` allows. It then:
- imports every `src` module in its own interpreter,
- executes `app.py` and fails on any exception,
- launches `streamlit run app.py` and waits for the health endpoint.

**Deploying a release to Streamlit Community Cloud:** after merging to `main`, **reboot the app** (*Manage app → ⋮ → Reboot app*). Cloud can apply new code to an already-running Python process. Modules loaded by the previous version then stay in memory, and a module new in the release can fail to import names that only exist in the new code (see Troubleshooting). A reboot starts a fresh process.

---

## Current Limitations

- **Memory-bound processing.** Files larger than 500,000 rows may be slow or exhaust session memory. The application warns at 100,000 rows and requires explicit acknowledgment at 500,000 rows.
- **No authentication.** The Streamlit application has no login gate. The [public demo](https://deltaanalysis.streamlit.app) is intended for synthetic or non-sensitive data only. For confidential financial, personal, or client data, run the app locally or on infrastructure your organization controls, with appropriate access controls. Do not upload such data to the public demo.
- **No persistent configuration.** Match key selections, field mappings, aliases and exception-rule edits must be re-entered each session.
- **No fuzzy matching (by design).** Records match only on exact normalized identifiers. Identical names on unmatched records are raised for review and never merged.
- **Not an HR system of record.** The Operational profile reports data discrepancies. It does not determine employment, eligibility, clearance, access or compliance status. More limitations are listed in [docs/OPERATIONAL_RECONCILIATION.md](docs/OPERATIONAL_RECONCILIATION.md#9-known-limitations).
- **CSV downloads are verbatim.** Per-category CSV files keep source values exactly, so a value beginning with `=` is not neutralized. Use the Excel workbook, which is protected against formula injection, for anything opened in a spreadsheet program. See [Security, privacy and deployment](docs/OPERATIONAL_RECONCILIATION.md#8-security-privacy-and-deployment).
- **Single-run comparison only.** The tool performs one comparison per session; scheduled or batch comparisons are not currently supported.

---

## Troubleshooting

| Symptom | Likely Cause | Resolution |
|---|---|---|
| `Columns not found in Source Dataset` | Selected column no longer matches after re-upload | Re-select match key columns after uploading a new file |
| `Key column counts must match` | Different number of key columns selected for each dataset | Select the same number of match key columns in both datasets |
| `Could not parse Excel file` | File is password-protected, corrupted, or unsupported format | Open the file in Excel, save as `.xlsx`, and re-upload |
| `The uploaded file contains no data rows` | File has a header row only | Confirm the file contains data rows below the header |
| No field-level differences shown | No comparison fields selected | Select non-key fields in Step 5 (or map them in the Operational table) to enable field-level change detection |
| `Conflicting aliases for ...` | One variant maps to two different standard values (possibly only after ignoring case) | Keep one standard value per variant in the alias table |
| `Comparison rule references ... column not found` | A mapped column is not in the prepared dataset | Re-check the field mapping after changing files or header rows |
| Fewer matched records in Operational mode | Strict duplicate handling excluded ambiguous identifiers | Review the Identity Reviews tab, or switch to "Keep first occurrence" |
| Deployed app fails with `ImportError: cannot import name ... from 'src....'` right after an upgrade, but runs locally | The hosting process still has the previous version's modules loaded | Reboot the app on Streamlit Community Cloud (*Manage app → ⋮ → Reboot app*); no code change is needed |
| Workbook tab name truncated warning | Sheet name exceeds Excel's 31-character limit | This is an openpyxl warning only; the workbook opens and functions correctly |

---

## Roadmap

### Near-Term
- [ ] Saved configuration profiles (persist key/comparison column selections across sessions)
- [x] Column mapping between differently named columns (v2.0)
- [ ] Carry reviewer statuses forward from a prior Action Required register (engine support exists via `review_statuses`; UI pending)
- [ ] PDF export option for leadership briefings

### Medium-Term
- [ ] Row-level analyst annotations in the Excel export
- [ ] CLI entry point for batch or scheduled comparisons
- [ ] Configurable reconciliation presets for common workflows (invoice-to-payment matching, period-over-period change tracking)

### Longer-Term
- [ ] Optional deployment guide for secure internal environments
- [ ] Database-backed processing for very large file comparisons
