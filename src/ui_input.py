"""
Streamlit input selector for one dataset: Upload CSV / Excel, or Paste Table.

Both paths produce the same raw, header-less, all-string table, so the rest
of the app (preparation, matching, classification, reporting) is identical
for uploaded and pasted data. Pasted text lives only in st.session_state
for the browser session; it is not written to disk, cached or logged.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import pandas as pd
import streamlit as st

from src.paste_input import (
    MAX_PASTE_CHARS,
    MAX_PASTE_ROWS,
    PASTE_FORMATS,
    PasteParseError,
    parse_pasted_table,
)

MODE_UPLOAD = "Upload CSV / Excel"
MODE_PASTE = "Paste table"

from src.reporting import PARTIAL_COVERAGE as COVERAGE_PARTIAL  # single source of truth
COVERAGE_COMPLETE = "Complete dataset"
COVERAGE_UPLOADED = "Full file as uploaded"


@dataclass
class DatasetInput:
    mode: str
    display_name: str
    uploaded_file: Optional[object] = None
    raw: Optional[pd.DataFrame] = None     # set for pasted input once parsed
    coverage: str = COVERAGE_UPLOADED
    error: Optional[str] = None
    metadata: dict = field(default_factory=dict)

    @property
    def is_paste(self) -> bool:
        return self.mode == MODE_PASTE

    @property
    def has_data(self) -> bool:
        return self.uploaded_file is not None or self.raw is not None

    def input_metadata(self) -> dict:
        """Keys merged into the prep metadata so reports record the input source."""
        meta = {
            "input_method": "Pasted table" if self.is_paste else "Uploaded file",
            "data_coverage": self.coverage,
        }
        meta.update(self.metadata)
        return meta


def _clear(key: str) -> None:
    st.session_state[key] = ""


def dataset_input(label: str, role: str, description: str, key: str) -> DatasetInput:
    """
    Render the input selector for one dataset.

    label       'Source Dataset' / 'Comparison Dataset'
    role        'Source' / 'Comparison' (used for the pasted-table display name)
    """
    st.markdown(description)
    mode = st.radio(
        f"Input method: {label}",
        options=[MODE_UPLOAD, MODE_PASTE],
        horizontal=True,
        key=f"input_mode_{key}",
        label_visibility="collapsed",
    )
    if mode == MODE_UPLOAD:
        f = st.file_uploader(
            f"Upload {label}",
            type=["csv", "xlsx", "xls"],
            key=f"upload_{key}",
            label_visibility="collapsed",
        )
        return DatasetInput(mode=mode, display_name=f.name if f else label, uploaded_file=f)

    fmt = st.selectbox(
        f"Pasted format: {label}",
        options=list(PASTE_FORMATS),
        format_func=PASTE_FORMATS.get,
        key=f"paste_fmt_{key}",
        help=(
            "Cells copied from Excel or Google Sheets paste as tab-separated text. Choose CSV only "
            "for comma-separated text, such as the contents of a .csv file."
        ),
    )
    text_key = f"paste_text_{key}"
    text = st.text_area(
        f"Paste table: {label}",
        key=text_key,
        height=180,
        # No max_chars: the browser would silently truncate a long paste.
        # parse_pasted_table rejects oversized input with an explicit message.
        placeholder="Select the cells in Excel or Google Sheets, including the header row, "
                    "copy (Ctrl+C / Cmd+C), and paste here.",
        help=(
            f"Up to {MAX_PASTE_ROWS:,} rows. Values are kept exactly as pasted: leading zeros, "
            "dates as written and empty cells are preserved. Press Ctrl+Enter or click outside the "
            "box to apply."
        ),
    )
    coverage = st.radio(
        f"What does the pasted table contain? ({label})",
        options=[COVERAGE_PARTIAL, COVERAGE_COMPLETE],
        key=f"paste_coverage_{key}",
        horizontal=True,
        help=(
            "Choose 'Complete dataset' only if every record of this dataset was pasted. With a "
            "partial selection, records missing from the paste will appear as one-sided results; "
            "that does not mean they are missing from the underlying system."
        ),
    )
    st.button("Clear pasted table", key=f"paste_clear_{key}", on_click=_clear, args=(text_key,))

    inp = DatasetInput(mode=mode, display_name=f"Pasted table ({role})", coverage=coverage)
    if not text or not text.strip():
        return inp
    try:
        table = parse_pasted_table(text, fmt)
    except PasteParseError as exc:
        inp.error = str(exc)
        st.error(f"{label}: {exc}")
        return inp

    inp.raw = table.raw
    inp.metadata = {"paste_format": PASTE_FORMATS[fmt]}
    st.success(
        f"{table.n_rows - 1:,} data row(s) and {table.n_columns:,} column(s) detected below the first "
        f"row" + (f"; {table.n_blank_rows:,} blank row(s)" if table.n_blank_rows else "")
        + (f"; {table.multiline_cells:,} cell(s) with line breaks" if table.multiline_cells else "")
        + ". Confirm the header row in Step 3."
    )
    with st.expander("Preview: headers and sample records", expanded=True):
        st.caption("First pasted row shown as headers; Step 3 lets you choose a different header row.")
        st.dataframe(table.preview(5), hide_index=True)
    return inp
