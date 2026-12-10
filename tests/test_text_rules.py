"""
Tests for configurable text comparison (v2.0): case-insensitivity,
whitespace handling, aliases, exact mode, blank handling, and the
default_text_options / field-mapping integration in run_delta.
"""
import pandas as pd
import pytest

from src.comparison import build_alias_lookup, compare_field_values, normalize_text_value
from src.delta_engine import run_delta


def _eq(a, b, **opts):
    return compare_field_values(a, b, {"type": "text", **opts})[0]


class TestLegacyTextBehaviourUnchanged:
    def test_case_sensitive_by_default(self):
        assert not _eq("Active", "ACTIVE")

    def test_trims_by_default(self):
        assert _eq("  Active ", "Active")

    def test_internal_whitespace_significant_by_default(self):
        assert not _eq("Full  Time", "Full Time")

    def test_null_strings_equal_blank_by_default(self):
        assert _eq("N/A", "")


class TestCaseAndWhitespace:
    def test_case_insensitive(self):
        assert _eq("Active", "ACTIVE", case_insensitive=True)

    def test_case_insensitive_still_detects_real_change(self):
        assert not _eq("Active", "Inactive", case_insensitive=True)

    def test_collapse_internal_whitespace(self):
        assert _eq("Full   Time", "Full Time", collapse_whitespace=True)

    def test_collapse_handles_tabs(self):
        assert _eq("Full\tTime", "Full Time", collapse_whitespace=True)

    def test_compared_values_are_returned(self):
        eq, a, b, issue = compare_field_values(
            " FULL  time", "Full Time",
            {"type": "text", "case_insensitive": True, "collapse_whitespace": True},
        )
        assert eq and a == b == "full time" and issue is None


class TestExactMode:
    def test_exact_preserves_whitespace(self):
        assert not _eq("Active ", "Active", text_mode="exact")

    def test_exact_preserves_null_strings(self):
        assert not _eq("N/A", "", text_mode="exact")

    def test_exact_none_and_empty_are_blank(self):
        assert _eq(None, "", text_mode="exact")
        assert _eq(float("nan"), "", text_mode="exact")

    def test_exact_with_case_insensitive(self):
        assert _eq("ABC", "abc", text_mode="exact", case_insensitive=True)

    def test_unknown_mode_raises(self):
        with pytest.raises(ValueError):
            normalize_text_value("x", {"text_mode": "fuzzy"})


class TestAliases:
    def test_alias_maps_variant_to_canonical(self):
        assert _eq("FT", "Full Time", aliases={"FT": "Full Time"})

    def test_alias_is_symmetric_across_sides(self):
        assert _eq("Full Time", "FT", aliases={"FT": "Full Time"})

    def test_two_variants_same_canonical(self):
        aliases = {"FT": "Full Time", "F/T": "Full Time"}
        assert _eq("FT", "F/T", aliases=aliases)

    def test_alias_respects_case_insensitive(self):
        assert _eq("ft", "FULL TIME", aliases={"FT": "Full Time"}, case_insensitive=True)

    def test_alias_case_sensitive_when_not_requested(self):
        assert not _eq("ft", "Full Time", aliases={"FT": "Full Time"})

    def test_alias_does_not_hide_real_difference(self):
        assert not _eq("PT", "Full Time", aliases={"FT": "Full Time"})

    def test_aliases_are_not_chained(self):
        # A -> B and B -> C: 'A' becomes 'B', not 'C'.
        assert not _eq("A", "C", aliases={"A": "B", "B": "C"})

    def test_conflicting_aliases_raise(self):
        with pytest.raises(ValueError, match="Conflicting"):
            build_alias_lookup({"aliases": {"FT": "Full Time", "ft": "Fixed Term"},
                                "case_insensitive": True})

    def test_blank_alias_raises(self):
        with pytest.raises(ValueError, match="blank"):
            build_alias_lookup({"aliases": {"": "Full Time"}})

    def test_blank_values_stay_blank(self):
        assert _eq("", None, aliases={"FT": "Full Time"})


class TestRunDeltaTextIntegration:
    def _frames(self):
        a = pd.DataFrame({"EmpID": ["E1", "E2", "E3"],
                          "Emp Type": ["FT", "Part Time", "Contractor"]})
        b = pd.DataFrame({"Employee Number": ["E1", "E2", "E3"],
                          "Employment Type": ["full time", "PART  TIME", "Full Time"]})
        return a, b

    def test_mapping_different_column_names_with_options(self):
        a, b = self._frames()
        r = run_delta(
            a, b, ["EmpID"], ["Employee Number"], ["Emp Type"], ["Employment Type"],
            default_text_options={"case_insensitive": True, "collapse_whitespace": True,
                                  "aliases": {"FT": "Full Time"}},
        )
        assert len(r.changed) == 1
        assert r.changed.iloc[0]["Key: EmpID"] == "E3"

    def test_default_options_do_not_override_explicit_rule(self):
        a, b = self._frames()
        rules = [{"column_a": "Emp Type", "column_b": "Employment Type", "type": "text",
                  "text_mode": "exact"}]
        r = run_delta(a, b, ["EmpID"], ["Employee Number"], ["Emp Type"], ["Employment Type"],
                      comparison_rules=rules,
                      default_text_options={"text_mode": "normalized", "case_insensitive": True})
        assert r.comparison_rules[0]["text_mode"] == "exact"
        assert r.comparison_rules[0]["case_insensitive"] is True

    def test_default_options_not_applied_to_numeric_rules(self):
        a = pd.DataFrame({"id": ["1"], "amt": ["10"]})
        b = pd.DataFrame({"id": ["1"], "amt": ["10.00"]})
        rules = [{"column_a": "amt", "column_b": "amt", "type": "numeric", "tolerance": 0}]
        r = run_delta(a, b, ["id"], ["id"], ["amt"], ["amt"], comparison_rules=rules,
                      default_text_options={"case_insensitive": True})
        assert "case_insensitive" not in r.comparison_rules[0]
        assert r.changed.empty

    def test_field_differences_preserve_original_values(self):
        a, b = self._frames()
        r = run_delta(a, b, ["EmpID"], ["Employee Number"], ["Emp Type"], ["Employment Type"],
                      default_text_options={"case_insensitive": True})
        fd = r.field_differences
        row = fd[fd["Record Key"] == "E2"].iloc[0]
        assert row["Source Value (Original)"] == "Part Time"
        assert row["Comparison Value (Original)"] == "PART  TIME"
        assert row["Source Value (Compared As)"] == "part time"
        assert row["Comparison Value (Compared As)"] == "part  time"
        assert row["Source Field"] == "Emp Type"
        assert row["Comparison Field"] == "Employment Type"

    def test_rule_with_missing_column_raises(self):
        a, b = self._frames()
        rules = [{"column_a": "Nope", "column_b": "Employment Type", "type": "text"}]
        with pytest.raises(ValueError, match="not found"):
            run_delta(a, b, ["EmpID"], ["Employee Number"], comparison_rules=rules)

    def test_conflicting_aliases_rejected_by_engine(self):
        a, b = self._frames()
        with pytest.raises(ValueError, match="Conflicting"):
            run_delta(a, b, ["EmpID"], ["Employee Number"], ["Emp Type"], ["Employment Type"],
                      default_text_options={"case_insensitive": True,
                                            "aliases": {"FT": "Full Time", "ft": "Fixed Term"}})
