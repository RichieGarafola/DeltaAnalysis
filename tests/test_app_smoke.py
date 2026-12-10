"""
Streamlit smoke tests (streamlit.testing AppTest).

AppTest cannot simulate file uploads, so the full app is checked for a
clean start and profile switching, and the Operational UI building blocks
are exercised directly with the synthetic sample data.
"""
from pathlib import Path

import pytest

pytest.importorskip("streamlit.testing.v1")
from streamlit.testing.v1 import AppTest  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
APP = str(ROOT / "app.py")


def test_app_starts_without_errors():
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    assert at.radio(key="profile").value == "General"
    assert any("Delta Analysis Tool" in m.value for m in at.markdown)


def test_operational_profile_shows_data_handling_notice():
    at = AppTest.from_file(APP, default_timeout=60).run()
    at.radio(key="profile").set_value("Operational Data").run()
    assert not at.exception
    assert any("Do not upload real employee" in w.value for w in at.warning)


def test_general_profile_has_no_operational_notice():
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not any("Do not upload real employee" in w.value for w in at.warning)


def _operational_pipeline_script():
    import sys
    from pathlib import Path

    import pandas as pd
    import streamlit as st

    root = Path.cwd()
    sys.path.insert(0, str(root))
    from src.delta_engine import run_delta
    from src.operational import classify_exceptions
    from src.reporting import build_identity_reviews_df
    from src.ui_operational import (
        PROFILE_OPERATIONAL, build_comparison_rules, context_roles_from, exception_rules_editor,
        identity_controls, mapping_editor, render_action_required, render_action_required_metrics,
        render_field_differences, render_identity_reviews, text_rule_controls,
    )

    a = pd.read_csv(root / "sample_data" / "active_roster.csv", dtype=str, keep_default_na=False)
    b = pd.read_csv(root / "sample_data" / "hr_system_extract.csv", dtype=str, keep_default_na=False)
    dup, partial = identity_controls(PROFILE_OPERATIONAL, False)
    m = mapping_editor(a, b, ["Employee ID"], ["Emp_ID"])
    pairs = list(zip(m["compare_cols_a"], m["compare_cols_b"]))
    labels = [x if x == y else f"{x} / {y}" for x, y in pairs]
    opts, per_field = text_rule_controls(labels, PROFILE_OPERATIONAL)
    opts["aliases"] = {"FT": "Full Time", "PT": "Part Time"}
    types = {lbl: m["types"].get(ca, "text") for lbl, (ca, _) in zip(labels, pairs)}
    rules = build_comparison_rules(pairs, labels, types, 0.0, "date_only", per_field, opts["aliases"])
    ex_rules = exception_rules_editor(m["field_roles"], m["required_a"], m["required_b"])
    r = run_delta(a, b, ["Employee ID"], ["Emp_ID"], m["compare_cols_a"], m["compare_cols_b"],
                  comparison_rules=rules, duplicate_policy=dup, partial_key_policy=partial,
                  default_text_options=opts)
    op = classify_exceptions(r, ex_rules, field_roles=m["field_roles"],
                             context_roles=context_roles_from(m["field_roles"]))
    st.session_state["mapping"] = m
    st.session_state["counts"] = (len(r.matched), op.total_exceptions, op.unique_records)

    def dl(label, df, name):
        st.download_button(label, df.to_csv(index=False).encode(), name, key=f"dl_{name}")

    render_action_required_metrics(op)
    render_action_required(op, dl)
    render_field_differences(r, dl)
    render_identity_reviews(build_identity_reviews_df(r), dl)


@pytest.fixture(scope="module")
def pipeline(monkeypatch_module):
    monkeypatch_module.chdir(ROOT)
    return AppTest.from_function(_operational_pipeline_script, default_timeout=60).run()


@pytest.fixture(scope="module")
def monkeypatch_module():
    mp = pytest.MonkeyPatch()
    yield mp
    mp.undo()


def test_operational_pipeline_renders(pipeline):
    assert not pipeline.exception


def test_mapping_suggestions_for_differently_named_columns(pipeline):
    m = pipeline.session_state["mapping"]
    pairs = dict(zip(m["compare_cols_a"], m["compare_cols_b"]))
    assert pairs["Department"] == "Division"
    assert pairs["Supervisor"] == "Manager"
    assert pairs["Employment Status"] == "Status"
    assert pairs["Effective Date"] == "Effective Dt"
    assert m["field_roles"]["status"] == ["Employment Status"]
    assert m["types"]["Effective Date"] == "date"


def test_strict_identity_defaults_and_counts(pipeline):
    matched, total, unique = pipeline.session_state["counts"]
    assert matched == 11  # strict duplicate quarantine is the Operational default
    # Documented demo result is 26 / 17 with three required fields ticked. The
    # UI defaults leave Required unticked, which removes the 4 required-field
    # exceptions; E1014 had no other exception, so unique records drop to 16.
    assert (total, unique) == (22, 16)


def test_action_required_filters_present(pipeline):
    labels = {ms.label for ms in pipeline.multiselect}
    assert {"Category", "Priority", "Status", "Department", "Contract"} <= labels


def test_filtering_by_priority(pipeline):
    pipeline.multiselect(key="ar_filter_Priority").set_value(["High"]).run()
    assert not pipeline.exception
    assert any("Showing" in m.value and "unique record" in m.value for m in pipeline.markdown)
