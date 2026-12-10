"""
Operational exception classification (Action Required layer).
"""
import pandas as pd
import pytest

from src.delta_engine import run_delta
from src.operational import (
    ExceptionRule,
    classify_exceptions,
    count_unique_records,
    default_general_rules,
    default_operational_rules,
    rules_from_frame,
    rules_to_frame,
    suggest_column_mapping,
    suggest_field_roles,
)

ROLES = {"name": ["name"], "status": ["status"], "department": ["dept"], "contract": ["contract"]}


def _run(a, b, policy="keep_first", **kw):
    cols = [c for c in a.columns if c != "id"]
    return run_delta(a, b, ["id"], ["id"], cols, cols, duplicate_policy=policy, **kw)


def _frames():
    a = pd.DataFrame({
        "id":       ["E1", "E2", "E3", "E4", "E5"],
        "name":     ["Avery Q", "Blake F", "Casey L", "Dana W", "Emery H"],
        "status":   ["Active", "Active", "Active", "", "Active"],
        "dept":     ["Ops", "Ops", "Fin", "Ops", "Ops"],
        "contract": ["C1", "C1", "C2", "C1", "C1"],
    })
    b = pd.DataFrame({
        "id":       ["E1", "E2", "E3", "E4", "E9"],
        "name":     ["Avery Q", "Blake F", "Casey L", "Dana W", "Emery H"],
        "status":   ["Active", "Leave", "Inactive", "Active", "Active"],
        "dept":     ["Ops", "Ops", "Ops", "Ops", "Ops"],
        "contract": ["C1", "C1", "C9", "C1", "C1"],
    })
    return a, b


def _cats(op):
    return op.register["Exception Category"].tolist()


class TestFieldMismatchClassification:
    def test_conflicting_status(self):
        a, b = _frames()
        op = classify_exceptions(_run(a, b), field_roles=ROLES)
        reg = op.register
        status = reg[reg["Exception Category"] == "Employment Status Mismatch"]
        assert sorted(status["Record Identifier"]) == ["E2", "E3"]

    def test_missing_status_is_separate_category(self):
        a, b = _frames()
        op = classify_exceptions(_run(a, b), field_roles=ROLES)
        reg = op.register
        missing = reg[reg["Exception Category"] == "Missing Employment Status"]
        assert missing["Record Identifier"].tolist() == ["E4"]
        assert "E4" not in reg[reg["Exception Category"] == "Employment Status Mismatch"]["Record Identifier"].tolist()

    def test_multiple_exceptions_per_record(self):
        a, b = _frames()
        op = classify_exceptions(_run(a, b), field_roles=ROLES)
        e3 = op.register[op.register["Record Identifier"] == "E3"]
        assert set(e3["Exception Category"]) == {
            "Employment Status Mismatch", "Department Mismatch", "Contract Assignment Mismatch"}

    def test_total_vs_unique_counts(self):
        a, b = _frames()
        op = classify_exceptions(_run(a, b), field_roles=ROLES)
        assert op.total_exceptions == len(op.register)
        # E2, E3, E4 (field diffs) + E5 (source only) + E9 (comparison only)
        assert op.unique_records == 5
        assert op.total_exceptions > op.unique_records

    def test_original_values_reported(self):
        a, b = _frames()
        op = classify_exceptions(_run(a, b), field_roles=ROLES)
        row = op.register[(op.register["Record Identifier"] == "E3")
                          & (op.register["Exception Category"] == "Contract Assignment Mismatch")].iloc[0]
        assert (row["Source Value"], row["Comparison Value"]) == ("C2", "C9")
        assert row["Source Field"] == "contract" and row["Comparison Field"] == "contract"
        assert row["Entity Name"] == "Casey L"

    def test_unassigned_fields_use_catch_all(self):
        a, b = _frames()
        op = classify_exceptions(_run(a, b), field_roles={"status": ["status"]})
        assert "Other Field Difference" in _cats(op)
        other = op.register[op.register["Exception Category"] == "Other Field Difference"]
        assert set(other["Source Field"]) == {"dept", "contract"}

    def test_mapped_comparison_columns(self):
        a = pd.DataFrame({"EmpID": ["E1"], "Emp Status": ["Active"]})
        b = pd.DataFrame({"Worker": ["E1"], "State": ["Terminated"]})
        r = run_delta(a, b, ["EmpID"], ["Worker"], ["Emp Status"], ["State"])
        op = classify_exceptions(r, field_roles={"status": ["Emp Status"]})
        row = op.register.iloc[0]
        assert row["Exception Category"] == "Employment Status Mismatch"
        assert (row["Source Field"], row["Comparison Field"]) == ("Emp Status", "State")


class TestOneSidedAndIdentity:
    def test_source_and_comparison_only(self):
        a, b = _frames()
        op = classify_exceptions(_run(a, b), field_roles=ROLES)
        reg = op.register
        assert reg[reg["Exception Category"] == "Source Only Record"]["Record Identifier"].tolist() == ["E5"]
        assert reg[reg["Exception Category"] == "Comparison Dataset Only"]["Record Identifier"].tolist() == ["E9"]

    def test_wording_avoids_consequential_determinations(self):
        text = " ".join(r.explanation + " " + r.recommended_action
                        for r in default_operational_rules(ROLES, ["dept"], ["dept"]))
        lowered = text.lower()
        for phrase in ("has been terminated", "is terminated", "revoke", "not eligible", "ineligible"):
            assert phrase not in lowered
        assert "does not establish" in lowered

    def test_identical_names_on_unmatched_records_are_review_only(self):
        a, b = _frames()
        r = _run(a, b)
        op = classify_exceptions(r, field_roles=ROLES)
        overlap = op.register[op.register["Exception Category"] == "Possible Identifier Discrepancy"]
        assert set(overlap["Record Identifier"]) == {"E5", "E9"}
        assert len(r.matched) == 4  # E5 and E9 were NOT matched on name

    def test_duplicates_quarantine_and_missing_ids(self):
        a = pd.DataFrame({"id": ["E1", "E1", "E2", ""], "status": ["A", "B", "A", "A"]})
        b = pd.DataFrame({"id": ["E1", "E2", None], "status": ["A", "A", "A"]})
        r = run_delta(a, b, ["id"], ["id"], ["status"], ["status"], duplicate_policy="quarantine")
        op = classify_exceptions(r, field_roles={"status": ["status"]})
        reg = op.register
        dup = reg[reg["Exception Category"] == "Duplicate Employee Identifier"]
        assert dup["Record Identifier"].tolist() == ["E1"] and dup.iloc[0]["Source Row"] == "1, 2"
        # The duplicated side is reported once as a duplicate; the single
        # counterpart in the other dataset is reported as excluded.
        amb = reg[reg["Exception Category"] == "Excluded From Matching (Ambiguous Identifier)"]
        assert amb["Record Identifier"].tolist() == ["E1"] and amb.iloc[0]["Dataset"] == "Comparison"
        assert amb.iloc[0]["Comparison Row"] == 1
        miss = reg[reg["Exception Category"] == "Missing Employee Identifier"]
        assert len(miss) == 2  # one per dataset; counted as distinct records
        assert miss["Record Identifier"].nunique() == 2

    def test_keep_first_duplicate_note(self):
        a = pd.DataFrame({"id": ["E1", "E1"], "status": ["A", "B"]})
        r = run_delta(a, a.iloc[[0]], ["id"], ["id"])
        op = classify_exceptions(r)
        dup = op.register[op.register["Exception Category"] == "Duplicate Employee Identifier"].iloc[0]
        assert "first row" in dup["Why Action Is Required"]

    def test_partial_composite_keys(self):
        a = pd.DataFrame({"emp": ["E1", "E2"], "org": ["", "O1"]})
        b = pd.DataFrame({"emp": ["E1", "E2"], "org": ["", "O1"]})
        r = run_delta(a, b, ["emp", "org"], ["emp", "org"], partial_key_policy="exclude")
        op = classify_exceptions(r)
        reg = op.register
        partial = reg[reg["Exception Category"] == "Incomplete Composite Identifier"]
        assert partial["Record Identifier"].tolist() == ["E1 | (blank)", "E1 | (blank)"]
        # Reported once (as incomplete), not also as a missing identifier.
        assert "Missing Employee Identifier" not in set(reg["Exception Category"])
        assert all("excluded from matching" in w for w in partial["Why Action Is Required"])
        assert op.unique_records == 1


class TestRequiredFields:
    def test_required_blank_detected_on_each_side(self):
        a, b = _frames()
        b.loc[b["id"] == "E1", "dept"] = ""
        rules = default_operational_rules(ROLES, ["status"], ["dept"])
        op = classify_exceptions(_run(a, b), rules, field_roles=ROLES)
        req = op.register[op.register["Exception Category"] == "Missing Required Field"]
        got = sorted(zip(req["Record Identifier"], req["Dataset"], req["Source Field"] + req["Comparison Field"]))
        assert got == [("E1", "Comparison", "dept"), ("E4", "Source", "status")]


class TestRuleConfiguration:
    def test_disabled_rules_skipped(self):
        a, b = _frames()
        rules = default_operational_rules(ROLES)
        for r in rules:
            if r.rule_id == "OP-SRC-ONLY":
                r.enabled = False
        op = classify_exceptions(_run(a, b), rules, field_roles=ROLES)
        assert "Source Only Record" not in _cats(op)

    def test_profile_filtering(self):
        a, b = _frames()
        op = classify_exceptions(_run(a, b), default_operational_rules(ROLES), profile="general")
        assert op.register.empty

    def test_general_profile_neutral_rules(self):
        a, b = _frames()
        op = classify_exceptions(_run(a, b), profile="general")
        assert "Field Difference" in _cats(op)
        assert all("employ" not in c.lower() for c in _cats(op))

    def test_custom_rule_and_priority(self):
        a, b = _frames()
        rules = [ExceptionRule("X-1", "Org Change", "field_mismatch", "Low", "why", "do",
                               comparison_fields=["dept"])]
        op = classify_exceptions(_run(a, b), rules)
        assert op.register["Exception Category"].tolist() == ["Org Change"]
        assert op.register.iloc[0]["Priority"] == "Low"

    @pytest.mark.parametrize("bad", [
        dict(trigger="nope"), dict(priority="Urgent"), dict(condition="sometimes"),
        dict(dataset="neither"), dict(profiles=["hr"]),
    ])
    def test_invalid_rules_rejected(self, bad):
        kw = dict(rule_id="R", category="C", trigger="source_only")
        kw.update(bad)
        with pytest.raises(ValueError):
            ExceptionRule(**kw).validate()

    def test_required_rule_needs_fields(self):
        with pytest.raises(ValueError):
            ExceptionRule("R", "C", "required_field_blank").validate()

    def test_frame_round_trip(self):
        rules = default_operational_rules(ROLES, ["dept"], ["dept"])
        assert rules_from_frame(rules_to_frame(rules)) == rules

    def test_sorted_by_priority_and_ids_sequential(self):
        a, b = _frames()
        op = classify_exceptions(_run(a, b), field_roles=ROLES)
        order = {"High": 0, "Medium": 1, "Low": 2}
        pr = op.register["Priority"].map(order).tolist()
        assert pr == sorted(pr)
        assert op.register["Exception ID"].iloc[0] == "EX-00001"

    def test_review_status_default_and_carry_over(self):
        a, b = _frames()
        op = classify_exceptions(_run(a, b), field_roles=ROLES)
        assert set(op.register["Review Status"]) == {"Unreviewed"}
        key = op.register.iloc[0]["Exception Key"]
        op2 = classify_exceptions(_run(a, b), field_roles=ROLES, review_statuses={key: "Resolved"})
        assert op2.register.set_index("Exception Key").loc[key, "Review Status"] == "Resolved"

    def test_context_columns_for_filtering(self):
        a, b = _frames()
        op = classify_exceptions(_run(a, b), field_roles=ROLES,
                                 context_roles={"Department": "dept", "Contract": "contract"})
        assert {"Department", "Contract"} <= set(op.register.columns)
        cmp_only = op.register[op.register["Record Identifier"] == "E9"].iloc[0]
        assert cmp_only["Department"] == "Ops"

    def test_count_unique_records_on_filtered_view(self):
        a, b = _frames()
        op = classify_exceptions(_run(a, b), field_roles=ROLES)
        high = op.register[op.register["Priority"] == "High"]
        assert count_unique_records(high) == high["Record Identifier"].nunique()

    def test_empty_result_produces_empty_register(self):
        a = pd.DataFrame({"id": ["1"], "x": ["a"]})
        op = classify_exceptions(run_delta(a, a.copy(), ["id"], ["id"], ["x"], ["x"]))
        assert op.register.empty and op.total_exceptions == 0 and op.unique_records == 0
        assert list(op.category_summary.columns) == ["Exception Category", "Priority", "Exceptions", "Unique Records"]


class TestSuggestions:
    def test_role_suggestions(self):
        roles = suggest_field_roles(["Emp Status", "Division", "Manager", "Contract No", "Full Name"])
        assert roles["status"] == ["Emp Status"]
        assert roles["department"] == ["Division"]
        assert roles["supervisor"] == ["Manager"]
        assert roles["contract"] == ["Contract No"]
        assert roles["name"] == ["Full Name"]

    def test_column_mapping_suggestions(self):
        m = suggest_column_mapping(
            ["Employee Name", "Department", "Status", "Job_Title"],
            ["Full Name", "Division", "status", "Job Title"],
        )
        assert m == {"Status": "status", "Job_Title": "Job Title",
                     "Employee Name": "Full Name", "Department": "Division"}

    def test_ambiguous_mapping_left_unmapped(self):
        m = suggest_column_mapping(["Dept"], ["Division", "Org Unit"])
        assert m == {}


class TestReleaseReviewFixes:
    def test_original_values_preserved_verbatim(self):
        a = pd.DataFrame({"id": ["1"], "s": ["N/A"]})
        b = pd.DataFrame({"id": ["1"], "s": ["Active"]})
        reg = classify_exceptions(run_delta(a, b, ["id"], ["id"], ["s"], ["s"]),
                                  field_roles={"status": ["s"]}).register
        row = reg.iloc[0]
        assert row["Exception Category"] == "Missing Employment Status"
        assert row["Source Value"] == "N/A"  # shown as uploaded, not ''

    def test_required_blank_shows_token_treated_as_blank(self):
        a = pd.DataFrame({"id": ["1"], "d": ["null"]})
        rules = default_operational_rules({}, ["d"], [])
        reg = classify_exceptions(run_delta(a, a.copy(), ["id"], ["id"]), rules).register
        req = reg[reg["Exception Category"] == "Missing Required Field"]
        assert req["Source Value"].tolist() == ["null (treated as blank)"]

    def test_disabling_all_rules_for_a_field_suppresses_it(self):
        a = pd.DataFrame({"id": ["1"], "s": ["A"]})
        b = pd.DataFrame({"id": ["1"], "s": ["B"]})
        rules = default_operational_rules({"status": ["s"]})
        for r in rules:
            if r.rule_id.startswith("OP-STATUS"):
                r.enabled = False
        reg = classify_exceptions(run_delta(a, b, ["id"], ["id"], ["s"], ["s"]), rules).register
        assert "Other Field Difference" not in set(reg["Exception Category"])

    def test_duplicate_rule_ids_rejected(self):
        rules = default_operational_rules({}) + [ExceptionRule("OP-SRC-ONLY", "X", "source_only")]
        a = pd.DataFrame({"id": ["1"]})
        with pytest.raises(ValueError, match="Duplicate rule_id"):
            classify_exceptions(run_delta(a, a, ["id"], ["id"]), rules)

    def test_name_overlap_one_exception_per_record(self):
        a = pd.DataFrame({"id": ["A1"], "n": ["Sam Lee"]})
        b = pd.DataFrame({"id": ["B1", "B2"], "n": ["Sam Lee", "sam  lee"]})
        reg = classify_exceptions(run_delta(a, b, ["id"], ["id"], ["n"], ["n"]),
                                  field_roles={"name": ["n"]}).register
        ov = reg[reg["Exception Category"] == "Possible Identifier Discrepancy"]
        assert sorted(ov["Record Identifier"]) == ["A1", "B1", "B2"]
        a1 = ov[ov["Record Identifier"] == "A1"].iloc[0]
        assert a1["Comparison Value"] == "B1, B2"

    def test_exception_keys_unique_even_with_repeated_partial_keys(self):
        a = pd.DataFrame({"e": ["E1", "E1"], "o": ["", ""]})
        r = run_delta(a, a.iloc[[0]], ["e", "o"], ["e", "o"], partial_key_policy="exclude")
        reg = classify_exceptions(r).register
        assert reg["Exception Key"].is_unique
        assert reg["Exception ID"].is_unique

    def test_classification_is_deterministic(self):
        a, b = _frames()
        r1 = classify_exceptions(_run(a, b), field_roles=ROLES).register
        r2 = classify_exceptions(_run(a, b), field_roles=ROLES).register
        pd.testing.assert_frame_equal(r1, r2)

    def test_row_order_does_not_change_classification(self):
        a, b = _frames()
        r1 = classify_exceptions(_run(a, b), field_roles=ROLES).register
        r2 = classify_exceptions(_run(a.iloc[::-1], b.iloc[::-1]), field_roles=ROLES).register
        cols = ["Record Identifier", "Exception Category", "Source Value", "Comparison Value"]
        key = lambda df: sorted(map(tuple, df[cols].values.tolist()))
        assert key(r1) == key(r2)
