"""
Reporting additions for v2.0 identity safeguards on the standard
(General profile) workbook: structure stays at 11 sheets; new facts are
added as rows only when relevant.
"""
import io

import pandas as pd
from openpyxl import load_workbook

from src.delta_engine import run_delta
from src.reporting import (
    _build_narrative,
    build_data_quality_df,
    build_identity_reviews_df,
    build_summary_df,
    export_to_excel,
)


def _composite():
    a = pd.DataFrame({"emp": ["E1", "E2", "", "E3", "E3"], "org": ["", "O1", "", "O1", "O1"]})
    b = pd.DataFrame({"emp": ["E1", "E2", "E3"], "org": ["", "O1", "O1"]})
    return a, b


class TestDataQualityFlags:
    def test_flags_partial_rows_matched(self):
        a, b = _composite()
        r = run_delta(a, b, ["emp", "org"], ["emp", "org"])
        flags = build_data_quality_df(r)["Flag"].tolist()
        assert flags.count("Missing Identifier") == 1
        assert flags.count("Partially Missing Composite Identifier (matched)") == 2

    def test_flags_partial_rows_excluded_without_double_listing(self):
        a, b = _composite()
        r = run_delta(a, b, ["emp", "org"], ["emp", "org"], partial_key_policy="exclude")
        dq = build_data_quality_df(r)
        assert (dq["Flag"] == "Partially Missing Composite Identifier (excluded from matching)").sum() == 2
        assert (dq["Flag"] == "Partially Missing Composite Identifier (matched)").sum() == 0

    def test_quarantined_rows_flagged(self):
        a, b = _composite()
        r = run_delta(a, b, ["emp", "org"], ["emp", "org"], duplicate_policy="quarantine")
        dq = build_data_quality_df(r)
        assert (dq["Flag"] == "Ambiguous Identifier (excluded from matching)").sum() == 3

    def test_legacy_single_key_flags_unchanged(self):
        a = pd.DataFrame({"id": ["1", ""]})
        r = run_delta(a, a.copy(), ["id"], ["id"])
        assert build_data_quality_df(r)["Flag"].tolist() == ["Missing Identifier", "Missing Identifier"]


class TestSummaryAndNarrative:
    def test_summary_rows_unchanged_for_v1_runs(self):
        a = pd.DataFrame({"id": ["1", "2"]})
        assert len(build_summary_df(run_delta(a, a.copy(), ["id"], ["id"]))) == 10

    def test_summary_adds_quarantine_rows(self):
        a, b = _composite()
        r = run_delta(a, b, ["emp", "org"], ["emp", "org"], duplicate_policy="quarantine")
        metrics = dict(zip(build_summary_df(r)["Metric"], build_summary_df(r)["Count"]))
        assert metrics["Source Quarantined Records"] == 2
        assert metrics["Source Partial Composite Keys"] == 1

    def test_narrative_describes_quarantine(self):
        a, b = _composite()
        r = run_delta(a, b, ["emp", "org"], ["emp", "org"], duplicate_policy="quarantine")
        text = dict(_build_narrative(r, "A", "B", "now"))["Duplicate Identifiers"]
        assert "no duplicated identifier was matched" in text
        assert "only the first occurrence" not in text

    def test_narrative_keep_first_wording_preserved(self):
        a, b = _composite()
        r = run_delta(a, b, ["emp", "org"], ["emp", "org"])
        assert "only the first occurrence" in dict(_build_narrative(r, "A", "B", "now"))["Duplicate Identifiers"]


def test_identity_reviews_row_numbers():
    a, b = _composite()
    r = run_delta(a, b, ["emp", "org"], ["emp", "org"])
    df = build_identity_reviews_df(r)
    dup = df[(df["Dataset"] == "Source") & (df["Review Type"] == "Duplicate Identifier")]
    assert dup["Row Number"].tolist() == [4, 5]
    missing = df[df["Review Type"] == "Missing Identifier"]
    assert missing["Row Number"].tolist() == [3]


def test_standard_workbook_still_11_sheets_with_policies():
    a, b = _composite()
    r = run_delta(a, b, ["emp", "org"], ["emp", "org"], duplicate_policy="quarantine",
                  partial_key_policy="exclude")
    wb = load_workbook(io.BytesIO(export_to_excel(r)))
    assert len(wb.sheetnames) == 11


def test_uploaded_formula_text_is_not_executable_in_workbook():
    import zipfile
    a = pd.DataFrame({"id": ["1", "2"], "v": ['=HYPERLINK("http://x","y")', "=1+1"]})
    data = export_to_excel(run_delta(a, a.copy(), ["id"], ["id"], ["v"], ["v"]))
    wb = load_workbook(io.BytesIO(data))
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                assert cell.data_type != "f", (ws.title, cell.coordinate)
    assert wb["Matched Records"]["B2"].value == '=HYPERLINK("http://x","y")'
    z = zipfile.ZipFile(io.BytesIO(data))
    assert not any("<f>" in z.read(n).decode() for n in z.namelist() if n.startswith("xl/worksheets/"))
