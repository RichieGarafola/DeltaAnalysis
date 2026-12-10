"""
Direct table paste input.

Covers the parser (TSV and CSV, quoting, multiline, empty cells, leading
zeros, malformed input, limits), equivalence with the upload path for all
four upload/paste combinations (financial and operational), coverage
disclosure, privacy, and export safeguards.
"""
import csv
import io
import logging
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import load_workbook

from src import paste_input
from src.delta_engine import run_delta
from src.io_utils import prepare_dataframe_from_raw, read_uploaded_file_raw
from src.operational import classify_exceptions, default_operational_rules
from src.paste_input import PasteParseError, parse_pasted_table
from src.reporting import PARTIAL_COVERAGE, coverage_note, export_to_excel

SAMPLE = Path(__file__).resolve().parent.parent / "sample_data"


class MockUploadedFile:
    def __init__(self, name: str, content: bytes):
        self.name = name
        self._buf = io.BytesIO(content)

    def read(self, n: int = -1):
        return self._buf.read(n)

    def seek(self, pos: int, whence: int = 0):
        return self._buf.seek(pos, whence)

    def tell(self):
        return self._buf.tell()

    def seekable(self):
        return True


def _as_excel_clipboard(rows) -> str:
    """Render rows the way Excel / Google Sheets put them on the clipboard."""
    buf = io.StringIO()
    csv.writer(buf, dialect="excel-tab", lineterminator="\r\n").writerows(rows)
    return buf.getvalue()


def _csv_rows(path: Path):
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.reader(fh))


def _raw(text, fmt="tsv"):
    return parse_pasted_table(text, fmt).raw


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

class TestTabSeparatedPaste:
    def test_basic_excel_paste_with_crlf_and_trailing_newline(self):
        t = parse_pasted_table("ID\tName\r\n001\tAvery\r\n002\tBlake\r\n")
        assert t.raw.values.tolist() == [["ID", "Name"], ["001", "Avery"], ["002", "Blake"]]
        assert (t.n_rows, t.n_columns) == (3, 2)

    def test_all_values_are_strings_and_verbatim(self):
        raw = _raw("ID\tAmount\tDate\tCode\n00042\t1,250.00\t1/6/2025\t  x  \n")
        assert raw.iloc[1].tolist() == ["00042", "1,250.00", "1/6/2025", "  x  "]
        assert all(isinstance(v, str) for v in raw.values.ravel())

    def test_empty_cells_preserved_in_position(self):
        raw = _raw("A\tB\tC\n1\t\t3\n\t2\t\n")
        assert raw.values.tolist() == [["A", "B", "C"], ["1", "", "3"], ["", "2", ""]]

    def test_quoted_multiline_and_embedded_tab(self):
        text = 'ID\tNote\r\n1\t"line one\nline two"\r\n2\t"has\ttab and ""quotes"""\r\n'
        t = parse_pasted_table(text)
        assert t.raw.iloc[1, 1] == "line one\nline two"
        assert t.raw.iloc[2, 1] == 'has\ttab and "quotes"'
        assert t.multiline_cells == 1 and t.n_rows == 3

    def test_inch_mark_inside_value_is_literal(self):
        assert _raw('ID\tSize\n1\t5" pipe\n').iloc[1, 1] == '5" pipe'

    def test_blank_lines_kept_as_blank_rows(self):
        t = parse_pasted_table("A\tB\n1\t2\n\n3\t4\n")
        assert t.n_blank_rows == 1 and t.raw.iloc[2].tolist() == ["", ""]

    def test_single_column_paste(self):
        assert _raw("ID\n001\n002\n").values.tolist() == [["ID"], ["001"], ["002"]]

    def test_bom_stripped(self):
        assert _raw("﻿ID\tX\n1\t2\n").iloc[0, 0] == "ID"

    def test_preview_has_headers_and_sample_rows(self):
        t = parse_pasted_table("ID\tName\n1\tA\n\n2\tB\n")
        p = t.preview()
        assert list(p.columns) == ["ID", "Name"] and len(p) == 2


class TestCsvPaste:
    def test_quoted_commas(self):
        raw = _raw('ID,Vendor,Amount\n001,"Sample Freight, Ltd.","1,250.00"\n', "csv")
        assert raw.iloc[1].tolist() == ["001", "Sample Freight, Ltd.", "1,250.00"]

    def test_multiline_csv(self):
        raw = _raw('ID,Note\n1,"a\nb"\n2,c\n', "csv")
        assert raw.iloc[1, 1] == "a\nb" and len(raw) == 3


class TestRejections:
    @pytest.mark.parametrize("text", ["", "   \n\t\n", None])
    def test_empty(self, text):
        with pytest.raises(PasteParseError):
            parse_pasted_table(text)

    def test_row_with_extra_cell_rejected_not_shifted(self):
        with pytest.raises(PasteParseError, match=r"line 3: 4 cells"):
            parse_pasted_table("A\tB\tC\n1\t2\t3\n4\t5\t6\t7\n")

    def test_row_with_missing_cell_rejected(self):
        with pytest.raises(PasteParseError, match=r"line 2: 2 cells"):
            parse_pasted_table("A\tB\tC\n1\t2\n")

    def test_unquoted_comma_in_csv_rejected(self):
        with pytest.raises(PasteParseError, match="commas inside values"):
            parse_pasted_table("ID,Vendor\n1,Freight, Ltd.\n", "csv")

    def test_unterminated_quote_rejected(self):
        with pytest.raises(PasteParseError, match="not closed"):
            parse_pasted_table('A\tB\n1\t"open\n2\tx\n')

    def test_text_after_closing_quote_rejected(self):
        with pytest.raises(PasteParseError):
            parse_pasted_table('A,B\n1,"x"y\n', "csv")

    def test_csv_text_in_tab_mode_is_ambiguous(self):
        with pytest.raises(PasteParseError, match="looks\\s+like CSV"):
            parse_pasted_table("ID,Name\n1,A\n2,B\n", "tsv")

    def test_spreadsheet_text_in_csv_mode_is_ambiguous(self):
        with pytest.raises(PasteParseError, match="tab-separated"):
            parse_pasted_table("ID\tName\n1\tA\n", "csv")

    def test_only_empty_cells(self):
        with pytest.raises(PasteParseError, match="only empty"):
            parse_pasted_table('""\t""\n""\t""\n')

    def test_unknown_format(self):
        with pytest.raises(PasteParseError):
            parse_pasted_table("a", "json")

    def test_row_limit(self, monkeypatch):
        monkeypatch.setattr(paste_input, "MAX_PASTE_ROWS", 3)
        with pytest.raises(PasteParseError, match="paste limit"):
            parse_pasted_table("A\n" + "x\n" * 10)

    def test_char_limit(self, monkeypatch):
        monkeypatch.setattr(paste_input, "MAX_PASTE_CHARS", 20)
        with pytest.raises(PasteParseError, match="Upload instead"):
            parse_pasted_table("A\tB\n" + "1\t2\n" * 10)

    def test_column_limit(self, monkeypatch):
        monkeypatch.setattr(paste_input, "MAX_PASTE_COLUMNS", 3)
        with pytest.raises(PasteParseError, match="column limit"):
            parse_pasted_table("a\tb\tc\td\n1\t2\t3\t4\n")


class TestDuplicateHeaders:
    def test_duplicate_headers_handled_like_uploads(self):
        text = "ID\tName\tName\n1\tA\tB\n"
        up = read_uploaded_file_raw(MockUploadedFile("x.csv", b"ID,Name,Name\n1,A,B\n"))
        df_p, meta_p, warn_p = prepare_dataframe_from_raw(_raw(text))
        df_u, meta_u, warn_u = prepare_dataframe_from_raw(up)
        pd.testing.assert_frame_equal(df_p, df_u)
        assert meta_p["duplicate_headers_renamed"] == meta_u["duplicate_headers_renamed"] == 1
        assert len(set(df_p.columns)) == 3


# ---------------------------------------------------------------------------
# Equivalence with uploads
# ---------------------------------------------------------------------------

def _upload_raw(path: Path):
    return read_uploaded_file_raw(MockUploadedFile(path.name, path.read_bytes()))


def _paste_raw(path: Path, fmt: str):
    rows = _csv_rows(path)
    if fmt == "tsv":
        return _raw(_as_excel_clipboard(rows), "tsv")
    return _raw(path.read_text(encoding="utf-8"), "csv")


@pytest.mark.parametrize("name", ["sample_a.csv", "sample_b.csv", "file_a.csv",
                                  "active_roster.csv", "hr_system_extract.csv"])
@pytest.mark.parametrize("fmt", ["tsv", "csv"])
def test_pasted_raw_identical_to_uploaded_raw(name, fmt):
    pd.testing.assert_frame_equal(_paste_raw(SAMPLE / name, fmt), _upload_raw(SAMPLE / name))


def test_xlsx_text_cells_identical_to_pasted():
    rows = [["ID", "Name", "Date"], ["00123", "Avery", "1/6/2025"], ["00124", "", "1/7/2025"]]
    buf = io.BytesIO()
    pd.DataFrame(rows[1:], columns=rows[0]).to_excel(buf, index=False)
    up = read_uploaded_file_raw(MockUploadedFile("x.xlsx", buf.getvalue()))
    pd.testing.assert_frame_equal(_raw(_as_excel_clipboard(rows)), up)


def _financial(raw_a, raw_b):
    a, _, _ = prepare_dataframe_from_raw(raw_a)
    b, _, _ = prepare_dataframe_from_raw(raw_b)
    cols = ["InvoiceAmount", "Status", "Reviewer", "InvoiceDate"]
    rules = [{"column_a": c, "column_b": c,
              "type": "numeric" if c == "InvoiceAmount" else "date" if c == "InvoiceDate" else "text",
              "tolerance": 0.01 if c == "InvoiceAmount" else None,
              "date_mode": "date_only" if c == "InvoiceDate" else None} for c in cols]
    return run_delta(a, b, ["InvoiceID"], ["InvoiceID"], cols, cols, comparison_rules=rules)


RESULT_TABLES = ["only_in_a", "only_in_b", "matched", "changed", "duplicates_a", "duplicates_b",
                 "blank_keys_a", "blank_keys_b", "field_differences"]

COMBOS = [("upload", "upload"), ("upload", "paste"), ("paste", "upload"), ("paste", "paste")]


def _source(kind, path):
    return _upload_raw(path) if kind == "upload" else _paste_raw(path, "tsv")


def _workbook_frames(data: bytes) -> dict:
    sheets = pd.read_excel(io.BytesIO(data), sheet_name=None, dtype=str, keep_default_na=False)
    meta = sheets["Analysis Metadata"]
    sheets["Analysis Metadata"] = meta[meta["Parameter"] != "Analysis Timestamp"]
    es = sheets["Executive Summary"]
    sheets["Executive Summary"] = es[es["Section"] != "Analysis Overview"]
    return sheets


class TestFinancialEquivalence:
    @pytest.fixture(scope="class")
    def baseline(self):
        return _financial(_upload_raw(SAMPLE / "sample_a.csv"), _upload_raw(SAMPLE / "sample_b.csv"))

    @pytest.mark.parametrize("kind_a,kind_b", COMBOS)
    def test_all_combinations_identical(self, baseline, kind_a, kind_b):
        r = _financial(_source(kind_a, SAMPLE / "sample_a.csv"), _source(kind_b, SAMPLE / "sample_b.csv"))
        for t in RESULT_TABLES:
            pd.testing.assert_frame_equal(getattr(r, t), getattr(baseline, t), obj=t)
        assert (r.total_a, r.total_b) == (baseline.total_a, baseline.total_b) == (11, 10)
        assert (len(r.only_in_a), len(r.only_in_b), len(r.matched)) == (2, 3, 7)

    @pytest.mark.parametrize("kind_a,kind_b", COMBOS)
    def test_exports_identical(self, baseline, kind_a, kind_b):
        r = _financial(_source(kind_a, SAMPLE / "sample_a.csv"), _source(kind_b, SAMPLE / "sample_b.csv"))
        got = _workbook_frames(export_to_excel(r, "A", "B"))
        exp = _workbook_frames(export_to_excel(baseline, "A", "B"))
        assert got.keys() == exp.keys()
        for name in exp:
            pd.testing.assert_frame_equal(got[name].reset_index(drop=True),
                                          exp[name].reset_index(drop=True), obj=name)


class TestOperationalEquivalence:
    COLS_A = ["Employee Name", "Employment Status", "Department", "Contract Number",
              "Supervisor", "Job Title", "Employment Type", "Effective Date"]
    COLS_B = ["Full Name", "Status", "Division", "Contract", "Manager", "Title", "Worker Type", "Effective Dt"]
    ROLES = {"name": ["Employee Name"], "status": ["Employment Status"], "department": ["Department"],
             "contract": ["Contract Number"], "supervisor": ["Supervisor"], "job_title": ["Job Title"],
             "employment_type": ["Employment Type"], "date": ["Effective Date"]}

    def _run(self, raw_a, raw_b):
        a, _, _ = prepare_dataframe_from_raw(raw_a)
        b, _, _ = prepare_dataframe_from_raw(raw_b)
        rules = [{"column_a": x, "column_b": y, "type": "date" if x == "Effective Date" else "text"}
                 for x, y in zip(self.COLS_A, self.COLS_B)]
        r = run_delta(a, b, ["Employee ID"], ["Emp_ID"], self.COLS_A, self.COLS_B, comparison_rules=rules,
                      duplicate_policy="quarantine",
                      default_text_options={"case_insensitive": True, "collapse_whitespace": True,
                                            "aliases": {"FT": "Full Time", "PT": "Part Time"}})
        ex = default_operational_rules(self.ROLES, ["Employment Status", "Department", "Contract Number"],
                                       ["Status", "Division", "Contract"])
        return r, classify_exceptions(r, ex, field_roles=self.ROLES)

    @pytest.mark.parametrize("kind_a,kind_b", COMBOS)
    def test_active_roster_identical(self, kind_a, kind_b):
        r0, op0 = self._run(_upload_raw(SAMPLE / "active_roster.csv"),
                            _upload_raw(SAMPLE / "hr_system_extract.csv"))
        r, op = self._run(_source(kind_a, SAMPLE / "active_roster.csv"),
                          _source(kind_b, SAMPLE / "hr_system_extract.csv"))
        pd.testing.assert_frame_equal(op.register, op0.register)
        assert (op.total_exceptions, op.unique_records, len(r.matched)) == (26, 17, 11)
        for t in RESULT_TABLES + ["quarantined_a", "quarantined_b"]:
            pd.testing.assert_frame_equal(getattr(r, t), getattr(r0, t), obj=t)
        assert r.row_numbers == r0.row_numbers


def test_synthetic_paste_example_expected_results():
    src = (SAMPLE / "paste_example" / "source_payments.tsv").read_text(encoding="utf-8")
    cmp_ = (SAMPLE / "paste_example" / "comparison_payments.tsv").read_text(encoding="utf-8")
    a, _, _ = prepare_dataframe_from_raw(_raw(src))
    b, _, _ = prepare_dataframe_from_raw(_raw(cmp_))
    cols = ["Vendor", "Amount", "PaidDate", "Note"]
    rules = [{"column_a": c, "column_b": c,
              "type": {"Amount": "numeric", "PaidDate": "date"}.get(c, "text"),
              "tolerance": 0.0 if c == "Amount" else None,
              "date_mode": "date_only" if c == "PaidDate" else None} for c in cols]
    r = run_delta(a, b, ["PaymentID"], ["PaymentID"], cols, cols, comparison_rules=rules)
    assert r.only_in_a["PaymentID"].tolist() == ["000103"]      # leading zeros preserved
    assert r.only_in_b["PaymentID"].tolist() == ["000105"]
    assert len(r.matched) == 3
    assert r.changed["Key: PaymentID"].tolist() == ["000102", "000104"]
    fd = r.field_differences
    assert set(zip(fd["Record Key"], fd["Source Field"])) == {("000102", "Amount"), ("000104", "Note")}


# ---------------------------------------------------------------------------
# Coverage disclosure, privacy and export safeguards
# ---------------------------------------------------------------------------

class TestCoverageDisclosure:
    def _result(self):
        a, _, _ = prepare_dataframe_from_raw(_raw("ID\tV\n1\tx\n2\ty\n"))
        return run_delta(a, a.iloc[[0]], ["ID"], ["ID"], ["V"], ["V"])

    def test_no_note_for_uploads_or_complete_pastes(self):
        assert coverage_note({"input_method": "Uploaded file", "data_coverage": "Full file as uploaded"},
                             {"data_coverage": "Complete dataset"}) is None
        assert coverage_note(None, None) is None

    def test_partial_note_and_workbook_disclosure(self):
        meta_a = {"input_method": "Uploaded file", "data_coverage": "Full file as uploaded"}
        meta_b = {"input_method": "Pasted table", "data_coverage": PARTIAL_COVERAGE,
                  "paste_format": "Tab-separated"}
        note = coverage_note(meta_a, meta_b)
        assert "Comparison dataset was supplied as a partial selection" in note
        wb = load_workbook(io.BytesIO(export_to_excel(self._result(), "A", "Pasted table (Comparison)",
                                                      source_prep_metadata=meta_a,
                                                      comparison_prep_metadata=meta_b)))
        sections = {wb["Executive Summary"].cell(row=i, column=1).value: wb["Executive Summary"].cell(row=i, column=2).value
                    for i in range(2, wb["Executive Summary"].max_row + 1)}
        assert "may exist in the full" in sections["Data Coverage"]
        params = {wb["Analysis Metadata"].cell(row=i, column=1).value: wb["Analysis Metadata"].cell(row=i, column=2).value
                  for i in range(2, wb["Analysis Metadata"].max_row + 1)}
        assert params["Comparison Input Method"] == "Pasted table"
        assert params["Comparison Data Coverage"] == PARTIAL_COVERAGE
        assert params["Source Input Method"] == "Uploaded file"
        assert len(wb.sheetnames) == 11

    def test_operational_summary_discloses_partial_data(self):
        r = self._result()
        op = classify_exceptions(r)
        meta = {"data_coverage": PARTIAL_COVERAGE}
        data = export_to_excel(r, operational=op, source_prep_metadata=meta)
        summary = pd.read_excel(io.BytesIO(data), sheet_name="Operational Summary")
        assert "Data Coverage" in summary["Measure"].tolist()


class TestPrivacyAndExportSafeguards:
    def test_parser_does_no_file_io_or_logging(self, monkeypatch, caplog):
        import builtins

        def no_open(*a, **k):
            raise AssertionError("parse_pasted_table must not open files")

        monkeypatch.setattr(builtins, "open", no_open)
        with caplog.at_level(logging.DEBUG):
            parse_pasted_table("ID\tSecret\n001\tsensitive-value\n")
        assert "sensitive-value" not in caplog.text and not caplog.records

    def test_input_modules_do_not_persist_or_cache(self):
        for mod in ("paste_input.py", "ui_input.py"):
            src = (Path(__file__).resolve().parent.parent / "src" / mod).read_text(encoding="utf-8")
            for forbidden in ("cache_data", "cache_resource", "logging", "print(", "to_csv(",
                              "open(", "tempfile", "requests", "urllib"):
                assert forbidden not in src, (mod, forbidden)

    def test_pasted_formula_text_is_inert_in_excel_export(self):
        text = 'ID\tV\n1\t=HYPERLINK("http://example.invalid","x")\n2\t@SUM(1)\n'
        a, _, _ = prepare_dataframe_from_raw(_raw(text))
        wb = load_workbook(io.BytesIO(export_to_excel(run_delta(a, a.copy(), ["ID"], ["ID"]))))
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    assert cell.data_type != "f"
        assert wb["Matched Records"]["B2"].value.startswith("=HYPERLINK")

    def test_csv_download_values_are_verbatim(self):
        # CSV downloads keep exact values (documented); pasting introduces no
        # new formulas because spreadsheets copy displayed values, not formulas.
        a, _, _ = prepare_dataframe_from_raw(_raw("ID\tV\n1\t=1+1\n"))
        r = run_delta(a, a.iloc[:0], ["ID"], ["ID"])
        assert "=1+1" in r.only_in_a.to_csv(index=False)
