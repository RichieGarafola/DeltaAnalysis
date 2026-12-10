"""
End-to-end: synthetic Active Roster vs. HR System Extract reconciliation.

Uses sample_data/active_roster.csv and sample_data/hr_system_extract.csv
(entirely fictional) with the configuration documented in
sample_data/OPERATIONAL_SAMPLE.md. Expected values are derived from the
dataset design, not from program output.
"""
import io
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import load_workbook

from src.delta_engine import run_delta
from src.operational import classify_exceptions, default_operational_rules
from src.reporting import OPERATIONAL_SHEETS, export_to_excel

SAMPLE = Path(__file__).resolve().parent.parent / "sample_data"

COLS_A = ["Employee Name", "Employment Status", "Department", "Contract Number",
          "Supervisor", "Job Title", "Employment Type", "Effective Date"]
COLS_B = ["Full Name", "Status", "Division", "Contract",
          "Manager", "Title", "Worker Type", "Effective Dt"]
ROLES = {
    "name": ["Employee Name"], "status": ["Employment Status"], "department": ["Department"],
    "contract": ["Contract Number"], "supervisor": ["Supervisor"], "job_title": ["Job Title"],
    "employment_type": ["Employment Type"], "date": ["Effective Date"],
}
TEXT_OPTIONS = {"case_insensitive": True, "collapse_whitespace": True,
                "aliases": {"FT": "Full Time", "PT": "Part Time"}}
CONTEXT = {"Department": "Department", "Contract": "Contract Number", "Status": "Employment Status"}


def _load():
    a = pd.read_csv(SAMPLE / "active_roster.csv", dtype=str, keep_default_na=False)
    b = pd.read_csv(SAMPLE / "hr_system_extract.csv", dtype=str, keep_default_na=False)
    return a, b


def _reconcile(policy="quarantine", text_options=TEXT_OPTIONS):
    a, b = _load()
    rules = [{"column_a": x, "column_b": y, "type": "date" if x == "Effective Date" else "text"}
             for x, y in zip(COLS_A, COLS_B)]
    r = run_delta(a, b, ["Employee ID"], ["Emp_ID"], COLS_A, COLS_B, comparison_rules=rules,
                  duplicate_policy=policy, default_text_options=text_options)
    ex_rules = default_operational_rules(
        ROLES, ["Employment Status", "Department", "Contract Number"], ["Status", "Division", "Contract"])
    op = classify_exceptions(r, ex_rules, field_roles=ROLES, context_roles=CONTEXT)
    return r, op


def _ids(op, category):
    reg = op.register
    return sorted(reg[reg["Exception Category"] == category]["Record Identifier"])


@pytest.fixture(scope="module")
def recon():
    return _reconcile()


class TestReconciliationCounts:
    def test_totals(self, recon):
        r, _ = recon
        assert (r.total_a, r.total_b) == (17, 17)

    def test_bidirectional_categories(self, recon):
        r, _ = recon
        # E1008 duplicated in roster, E1016 duplicated in HR: quarantined.
        assert len(r.matched) == 11
        assert sorted(r.only_in_a["Employee ID"]) == ["E1009", "E1012"]
        assert sorted(r.only_in_b["Emp_ID"]) == ["E1210", "E1212"]
        assert len(r.blank_keys_a) == 1 and len(r.blank_keys_b) == 1
        assert sorted(set(r.quarantined_a["Employee ID"])) == ["E1008", "E1016"]

    def test_every_row_accounted_for(self, recon):
        r, _ = recon
        assert len(r.matched) + len(r.only_in_a) + len(r.blank_keys_a) + len(r.quarantined_a) == r.total_a
        assert len(r.matched) + len(r.only_in_b) + len(r.blank_keys_b) + len(r.quarantined_b) == r.total_b

    def test_equivalent_formatting_is_not_a_difference(self, recon):
        r, _ = recon
        changed = set(r.changed["Key: Employee ID"])
        # E1001: date formats differ; E1002: case/whitespace/FT alias; E1014: PT alias
        assert not {"E1001", "E1002", "E1014"} & changed
        assert changed == {"E1003", "E1004", "E1005", "E1006", "E1007", "E1011", "E1013", "E1015"}

    def test_without_text_options_formatting_differences_surface(self):
        r, _ = _reconcile(text_options=None)
        assert {"E1002", "E1014"} <= set(r.changed["Key: Employee ID"])


class TestActionRequired:
    def test_categories(self, recon):
        _, op = recon
        assert _ids(op, "Source Only Record") == ["E1009", "E1012"]
        assert _ids(op, "Comparison Dataset Only") == ["E1210", "E1212"]
        assert _ids(op, "Contract Assignment Mismatch") == ["E1003", "E1015"]
        assert _ids(op, "Department Mismatch") == ["E1004", "E1013", "E1015"]
        assert _ids(op, "Employment Status Mismatch") == ["E1005", "E1015"]
        assert _ids(op, "Missing Employment Status") == ["E1007"]
        assert _ids(op, "Supervisor Mismatch") == ["E1006"]
        assert _ids(op, "Name Review") == ["E1011"]
        assert _ids(op, "Duplicate Employee Identifier") == ["E1008", "E1016"]
        assert _ids(op, "Excluded From Matching (Ambiguous Identifier)") == ["E1008", "E1016"]
        assert _ids(op, "Possible Identifier Discrepancy") == ["E1012", "E1212"]
        assert len(_ids(op, "Missing Employee Identifier")) == 2
        assert _ids(op, "Missing Required Field") == ["E1007", "E1013", "E1014", "E1014"]

    def test_fully_matched_records_have_no_exceptions(self, recon):
        _, op = recon
        assert not {"E1001", "E1002"} & set(op.register["Record Identifier"])

    def test_multiple_exceptions_for_one_record(self, recon):
        _, op = recon
        cats = set(op.register[op.register["Record Identifier"] == "E1015"]["Exception Category"])
        assert cats == {"Employment Status Mismatch", "Contract Assignment Mismatch", "Department Mismatch"}

    def test_exception_and_unique_totals(self, recon):
        _, op = recon
        assert op.total_exceptions == 26
        assert op.unique_records == 17
        assert op.category_summary["Exceptions"].sum() == op.total_exceptions

    def test_names_did_not_drive_matching(self, recon):
        r, _ = recon
        # Morgan Ellery exists as E1012 (roster) and E1212 (HR): never matched.
        assert "E1012" not in set(r.matched["Source: Employee ID"])

    def test_keep_first_mode_matches_first_duplicate(self):
        r, op = _reconcile(policy="keep_first")
        assert len(r.matched) == 13
        assert "Excluded From Matching (Ambiguous Identifier)" not in set(op.register["Exception Category"])


class TestOperationalWorkbook:
    @pytest.fixture(scope="class")
    def wb(self, recon):
        r, op = recon
        data = export_to_excel(r, "active_roster.csv", "hr_system_extract.csv", operational=op)
        return load_workbook(io.BytesIO(data))

    def test_sheets(self, wb):
        for name in OPERATIONAL_SHEETS + ["Executive Summary", "Changed Records", "Data Quality Flags",
                                          "Source Only Records", "Comparison Only Records"]:
            assert name in wb.sheetnames
        assert len(wb.sheetnames) == 16

    def test_register_matches_result(self, wb, recon):
        _, op = recon
        df = pd.read_excel(io.BytesIO(_save(wb)), sheet_name="Action Required Register", dtype=str)
        assert len(df) == op.total_exceptions
        for col in ("Record Identifier", "Entity Name", "Exception Category", "Source Field",
                    "Source Value", "Comparison Field", "Comparison Value", "Why Action Is Required",
                    "Recommended Follow-Up", "Priority", "Review Status"):
            assert col in df.columns
        assert set(df["Review Status"]) == {"Unreviewed"}
        assert "_identity" not in df.columns

    def test_summary_counts_derive_from_results(self, wb, recon):
        _, op = recon
        ws = wb["Operational Summary"]
        values = {ws.cell(row=i, column=1).value: ws.cell(row=i, column=2).value
                  for i in range(2, ws.max_row + 1)}
        assert values["Total Exceptions"] == op.total_exceptions
        assert values["Unique Affected Records"] == op.unique_records
        assert values["Matched Records"] == 11
        assert "does not determine employment" in ws.cell(row=2, column=3).value

    def test_field_level_differences_keep_originals(self, wb):
        df = pd.read_excel(io.BytesIO(_save(wb)), sheet_name="Field-Level Differences", dtype=str)
        e1011 = df[df["Record Key"] == "E1011"].iloc[0]
        assert e1011["Source Value (Original)"] == "Kai Sutton"
        assert e1011["Comparison Value (Compared As)"] == "kai sutton-reed"

    def test_identity_reviews_and_rules(self, wb):
        df = pd.read_excel(io.BytesIO(_save(wb)), sheet_name="Identity Reviews", dtype=str)
        assert set(df["Review Type"]) >= {"Duplicate Identifier", "Missing Identifier", "Ambiguous Identifier"}
        rules = pd.read_excel(io.BytesIO(_save(wb)), sheet_name="Exception Rules", dtype=str)
        assert "OP-STATUS" in set(rules["Rule ID"])

    def test_comparison_rules_show_text_options_and_roles(self, wb):
        df = pd.read_excel(io.BytesIO(_save(wb)), sheet_name="Comparison Rules", dtype=str)
        row = df[df["Source Field"] == "Employment Type"].iloc[0]
        assert row["Comparison Field"] == "Worker Type"
        assert row["Case Insensitive"] == "Yes"
        assert "FT = Full Time" in row["Aliases"]
        assert row["Field Role"] == "employment_type"

    def test_metadata_records_policies(self, wb):
        ws = wb["Analysis Metadata"]
        params = {ws.cell(row=i, column=1).value: ws.cell(row=i, column=2).value
                  for i in range(2, ws.max_row + 1)}
        assert params["Duplicate Key Handling"].startswith("Strict")
        assert params["Analysis Profile"] == "Operational"

    def test_data_quality_flags_list_quarantined_rows(self, wb):
        df = pd.read_excel(io.BytesIO(_save(wb)), sheet_name="Data Quality Flags", dtype=str)
        assert (df["Flag"] == "Ambiguous Identifier (excluded from matching)").sum() == 6
        assert (df["Flag"] == "Missing Identifier").sum() == 2

    def test_general_export_unchanged_without_operational(self, recon):
        r, _ = recon
        wb = load_workbook(io.BytesIO(export_to_excel(r)))
        assert len(wb.sheetnames) == 11
        assert not set(OPERATIONAL_SHEETS) & set(wb.sheetnames)


def _save(wb) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class TestConsistencyAndTraceability:
    def test_counts_internally_consistent(self, recon):
        _, op = recon
        reg = op.register
        assert op.total_exceptions == len(reg) == op.category_summary["Exceptions"].sum() \
            == op.priority_summary["Exceptions"].sum()
        assert op.unique_records == reg["_identity"].nunique()
        assert reg["Exception ID"].is_unique and reg["Exception Key"].is_unique
        # per-category unique counts never exceed exceptions
        assert (op.category_summary["Unique Records"] <= op.category_summary["Exceptions"]).all()

    def test_excel_register_equals_in_memory_register(self, recon):
        r, op = recon
        data = export_to_excel(r, operational=op)
        xl = pd.read_excel(io.BytesIO(data), sheet_name="Action Required Register", dtype=str,
                           keep_default_na=False)
        mem = op.register_for_display().astype(str)
        assert list(xl.columns) == list(mem.columns)
        assert xl["Exception Key"].tolist() == mem["Exception Key"].tolist()
        assert xl["Source Value"].tolist() == mem["Source Value"].tolist()
        summary = pd.read_excel(io.BytesIO(data), sheet_name="Operational Summary")
        cats = summary[summary["Measure"].str.startswith("Category: ")]
        assert cats["Value"].astype(int).sum() == len(xl)

    def test_row_references_point_at_prepared_rows(self, recon):
        r, op = recon
        a, b = _load()
        reg = op.register
        for _, e in reg.iterrows():
            if e["Exception Category"] in ("Missing Employee Identifier", "Duplicate Employee Identifier",
                                           "Possible Identifier Discrepancy"):
                continue
            if str(e["Source Row"]).isdigit():
                assert a.iloc[int(e["Source Row"]) - 1]["Employee ID"].strip() == e["Record Identifier"]
            if str(e["Comparison Row"]).isdigit():
                assert b.iloc[int(e["Comparison Row"]) - 1]["Emp_ID"].strip() == e["Record Identifier"]

    def test_field_differences_trace_to_original_cells(self, recon):
        r, _ = recon
        a, b = _load()
        for _, d in r.field_differences.iterrows():
            assert a.iloc[d["Source Row"] - 1][d["Source Field"]] == d["Source Value (Original)"]
            assert b.iloc[d["Comparison Row"] - 1][d["Comparison Field"]] == d["Comparison Value (Original)"]

    def test_register_values_match_field_differences(self, recon):
        r, op = recon
        fd = r.field_differences.set_index(["Record Key", "Source Field"])
        mism = op.register[op.register["Rule ID"].isin(
            ["OP-STATUS", "OP-STATUS-MISSING", "OP-CONTRACT", "OP-DEPARTMENT", "OP-SUPERVISOR", "OP-NAME"])]
        assert len(mism) > 0
        for _, e in mism.iterrows():
            d = fd.loc[(e["Record Identifier"], e["Source Field"])]
            assert e["Source Value"] == d["Source Value (Original)"]
            assert e["Comparison Value"] == d["Comparison Value (Original)"]
