"""
Direct table paste input.

Parses text pasted from Excel, Google Sheets or another tabular source
into the same raw, header-less, all-string DataFrame that
io_utils.read_uploaded_file_raw returns for an uploaded file. Pasted data
therefore goes through the existing header/row preparation, matching,
identity safeguards, classification and reporting unchanged.

Parsing rules
-------------
* Formats: 'tsv' (tab-separated; what Excel and Google Sheets put on the
  clipboard) and 'csv' (comma-separated; chosen explicitly).
* Parsing uses the standard csv module in strict mode: quoted fields may
  contain the delimiter, doubled quotes ("") and line breaks, exactly as
  Excel and Google Sheets emit them. Malformed quoting (an unterminated
  quote, text after a closing quote) is an error, never a guess.
* Every value is kept as the exact source string: leading zeros
  ('00123'), dates as written ('1/6/2025'), surrounding spaces and empty
  cells ('') are preserved. Nothing is converted to numbers or dates.
* Every non-blank row must have the same number of cells. A row with more
  or fewer cells is rejected with its line number, so columns are never
  silently shifted. Completely empty lines are kept as blank rows (removed
  later by the standard "drop blank rows" preparation option).
* If the selected format looks wrong (tab format with no tabs but commas
  on every line, or the reverse), parsing stops and asks the analyst to
  choose the format, rather than guessing.

Nothing in this module writes to disk, logs or caches the pasted text.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from typing import List, Optional

import pandas as pd

PASTE_FORMATS = {
    "tsv": "Tab-separated (copied from Excel / Google Sheets)",
    "csv": "CSV (comma-separated text)",
}

# Limits for pasted input. Larger tables should be saved and uploaded,
# which is faster in the browser and supports the large-file safeguards.
MAX_PASTE_CHARS = 5_000_000
MAX_PASTE_ROWS = 50_000
MAX_PASTE_COLUMNS = 500

_DELIMITERS = {"tsv": "\t", "csv": ","}


class PasteParseError(ValueError):
    """Raised with an analyst-readable message when pasted text is rejected."""


@dataclass
class PastedTable:
    raw: pd.DataFrame          # integer-indexed columns, all str (like read_uploaded_file_raw)
    fmt: str
    n_rows: int                # rows including the header row and blank rows
    n_columns: int
    n_blank_rows: int
    multiline_cells: int       # cells containing a line break

    def preview(self, n: int = 5) -> pd.DataFrame:
        """First row as header, next n non-blank rows as sample records."""
        header = [str(v) for v in self.raw.iloc[0].tolist()]
        body = self.raw.iloc[1:]
        body = body[~body.apply(lambda r: all(str(v).strip() == "" for v in r), axis=1)].head(n)
        cols = _unique_labels(header)
        out = body.copy()
        out.columns = cols
        return out.reset_index(drop=True)


def _unique_labels(names: List[str]) -> List[str]:
    """Display-only labels: blank -> 'Column N', duplicates suffixed."""
    seen: dict = {}
    out = []
    for i, n in enumerate(names, start=1):
        label = n.strip() or f"Column {i}"
        if label in seen:
            seen[label] += 1
            label = f"{label} ({seen[label]})"
        else:
            seen[label] = 1
        out.append(label)
    return out


def _check_format(lines: List[str], fmt: str) -> None:
    """Stop when the chosen format is clearly not what was pasted."""
    data_lines = [ln for ln in lines if ln.strip()]
    if not data_lines:
        return
    has_tab = any("\t" in ln for ln in data_lines)
    comma_every_line = all("," in ln for ln in data_lines)
    if fmt == "tsv" and not has_tab and comma_every_line and len(data_lines) > 1:
        raise PasteParseError(
            "The text contains no tab characters but every line contains a comma, so it looks "
            "like CSV. Choose the CSV format, or copy the cells directly from Excel or "
            "Google Sheets (which paste as tab-separated)."
        )
    if fmt == "csv" and has_tab and not any("," in ln for ln in data_lines):
        raise PasteParseError(
            "The text contains tab characters and no commas, so it looks like a table copied from "
            "a spreadsheet. Choose the tab-separated format."
        )


def parse_pasted_table(text: Optional[str], fmt: str = "tsv") -> PastedTable:
    """
    Parse pasted text into a raw table. Raises PasteParseError on rejection.

    The first row is expected to be the header row, but no header is assigned
    here; Step 3 (Prepare Headers and Rows) does that exactly as for uploads.
    """
    if fmt not in _DELIMITERS:
        raise PasteParseError(f"Unknown paste format {fmt!r}; choose one of {list(PASTE_FORMATS)}.")
    if text is None or not text.strip():
        raise PasteParseError("Nothing was pasted. Copy the table, including its header row, and paste it.")
    if len(text) > MAX_PASTE_CHARS:
        raise PasteParseError(
            f"The pasted text is {len(text):,} characters, above the {MAX_PASTE_CHARS:,}-character "
            "paste limit. Save the data as CSV or Excel and use Upload instead."
        )

    text = text.lstrip("﻿")
    # Spreadsheet clipboards end with a line break; drop trailing empty lines only.
    text = text.rstrip("\r\n")

    _check_format(text.replace("\r\n", "\n").split("\n"), fmt)

    reader = csv.reader(io.StringIO(text, newline=""), delimiter=_DELIMITERS[fmt],
                        quotechar='"', doublequote=True, strict=True)
    rows: List[List[str]] = []
    line_starts: List[int] = []
    try:
        for row in reader:
            rows.append(row)
            line_starts.append(reader.line_num)
            if len(rows) > MAX_PASTE_ROWS + 1:
                raise PasteParseError(
                    f"The pasted table has more than {MAX_PASTE_ROWS:,} rows, the paste limit. "
                    "Save the data as CSV or Excel and use Upload instead."
                )
    except csv.Error as exc:
        raise PasteParseError(
            f"The pasted text could not be parsed near line {reader.line_num}: {exc}. "
            "This usually means a quote (\") is not closed or text follows a closing quote. "
            "Copy the cells again directly from the spreadsheet, or fix the quoting."
        ) from exc

    if not rows:
        raise PasteParseError("Nothing was pasted.")

    widths = [len(r) for r in rows if any(c != "" for c in r)]
    if not widths:
        raise PasteParseError("The pasted table contains only empty cells.")
    expected = next(len(r) for r in rows if any(c != "" for c in r))
    if expected > MAX_PASTE_COLUMNS:
        raise PasteParseError(
            f"The pasted table has {expected:,} columns, above the {MAX_PASTE_COLUMNS:,}-column limit."
        )

    bad = []
    for i, r in enumerate(rows):
        if any(c != "" for c in r) and len(r) != expected:
            bad.append((line_starts[i], len(r)))
    if bad:
        shown = "; ".join(f"line {ln}: {w} cells" for ln, w in bad[:5])
        more = f" (and {len(bad) - 5} more)" if len(bad) > 5 else ""
        raise PasteParseError(
            f"Rows have different numbers of cells. The first row has {expected} cells, but "
            f"{shown}{more}. Rows were not accepted, so no columns could be shifted. Check for "
            f"{'commas inside values that are not quoted, ' if fmt == 'csv' else ''}"
            "merged cells, or a partial row selection, then copy the table again."
        )

    blank = 0
    normalized = []
    for r in rows:
        if not any(c != "" for c in r):
            normalized.append([""] * expected)
            blank += 1
        else:
            normalized.append(r)

    raw = pd.DataFrame(normalized, dtype=str)
    raw.columns = range(expected)
    multiline = int(sum(("\n" in c or "\r" in c) for r in normalized for c in r))
    return PastedTable(raw=raw, fmt=fmt, n_rows=len(raw), n_columns=expected,
                       n_blank_rows=blank, multiline_cells=multiline)
