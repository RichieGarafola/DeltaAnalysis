# Changelog

All notable changes to DeltaAnalysis. Versions follow [Semantic Versioning](https://semver.org/). Each version has an annotated git tag and a GitHub Release.

## [2.0.0] - 2026-12-09

Financial & Operational Data Reconciliation. Covers everything merged after v1.2.1.

### Added
- **Operational Data profile** (optional), for rosters, HR extracts, contract assignment reports and organizational datasets. The default General profile and its 11-tab workbook are unchanged.
- **Explicit field mapping** between differently named columns, with suggestions that are never applied silently.
- **Configurable text rules** for each field: exact or normalized, case-insensitive, whitespace collapsing, and aliases such as `FT` = `Full Time`. Conflicting or blank aliases are rejected.
- **Identity safeguards:**
  - Strict duplicate quarantine (the Operational default).
  - Partial-key flag or exclude.
  - Ambiguous-identity and missing-key detection.
  - Unmatched-name overlap raised for review, never merged; there is no fuzzy matching.
- **Action Required register:** configurable exception rules, a stable Exception Key, Review Status, and summaries by rule, severity and owner.
- **Five operational Excel sheets** (Operational Summary, Action Required, Data Quality, Identity Reviews, Exception Rules), added only for the Operational profile.
- **Field Differences** detail with original and compared-as values and source row numbers.
- **Synthetic Active Roster demo:** `sample_data/active_roster.csv`, `hr_system_extract.csv` and `OPERATIONAL_SAMPLE.md`.
- **Operational guide:** `docs/OPERATIONAL_RECONCILIATION.md`, covering architecture, data dictionary, security and upgrade notes.

### Fixed
- **Composite keys:** values containing `|` can no longer collide, and an all-blank multi-column key is treated as a blank key.
- **Excel export:** values that begin with `=` are written as text, never as live formulas.
- **Field-Level Differences chart:** counts only engine-reported changes (#2).
- **Executive Summary:** now points to the Changed Records worksheet (#3).

### Changed
- **Upgrade impact:** single-column keys give identical results. Multi-column keys that were entirely blank, or whose values contain `|`, can produce different, corrected results. See [Upgrade notes](docs/OPERATIONAL_RECONCILIATION.md#10-upgrade-notes-impact-on-historical-results).

### Unchanged
- `requirements.txt`, CI and deployment configuration.
- Financial results for the bundled samples are identical to v1.2.1 plus fixes #2 and #3 (44 result tables compared).

### Known limitations
- **CSV downloads** keep values verbatim, so a value beginning with `=` is not neutralized; Excel downloads are protected. See the security notes.
- **Not for confidential HR data on the public demo.** The hosted demo has no authentication: use synthetic or non-sensitive data there, and a local or secured installation for real records.

## [1.2.1] - 2026-11-08

Bidirectional reconciliation of two CSV or Excel datasets: a data preparation step, text, numeric and date comparison, an interactive dashboard and an 11-tab Excel workbook. See the [v1.2.1 release](https://github.com/RichieGarafola/DeltaAnalysis/releases/tag/v1.2.1).

[2.0.0]: https://github.com/RichieGarafola/DeltaAnalysis/releases/tag/v2.0.0
[1.2.1]: https://github.com/RichieGarafola/DeltaAnalysis/releases/tag/v1.2.1
