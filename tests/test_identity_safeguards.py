"""
Identity safeguards (v2.0): composite-key collision prevention, fully and
partially blank composite keys, strict duplicate quarantine, row
traceability, and record-count reconciliation (nothing silently dropped).
"""
import pandas as pd
import pytest

from src.delta_engine import run_delta
from src.normalization import build_composite_key, display_key, key_completeness


def _accounted_a(r):
    """Every Source row must land in exactly one terminal category."""
    if r.duplicate_policy == "quarantine":
        return len(r.matched) + len(r.only_in_a) + len(r.blank_keys_a) + len(r.quarantined_a)
    # keep_first: non-first duplicate rows are reported only in duplicates_a
    extra_dupes = _non_first_dupes(r.duplicates_a, r.key_cols_a)
    return len(r.matched) + len(r.only_in_a) + len(r.blank_keys_a) + extra_dupes


def _non_first_dupes(df, key_cols):
    if df.empty:
        return 0
    return len(df) - build_composite_key(df, key_cols).nunique()


class TestCompositeKeyCollisions:
    def test_separator_inside_values_does_not_collide(self):
        df = pd.DataFrame({"a": ["A||B", "A"], "b": ["C", "B||C"]})
        keys = build_composite_key(df, ["a", "b"])
        assert keys[0] != keys[1]

    def test_backslash_values_do_not_collide(self):
        df = pd.DataFrame({"a": ["A\\", "A"], "b": ["|B", "\\|B"]})
        keys = build_composite_key(df, ["a", "b"])
        assert keys[0] != keys[1]

    def test_ordinary_keys_unchanged_from_v1(self):
        df = pd.DataFrame({"a": ["X", "Y"], "b": ["1", "2"]})
        assert build_composite_key(df, ["a", "b"]).tolist() == ["X||1", "Y||2"]

    def test_engine_does_not_match_colliding_keys(self):
        a = pd.DataFrame({"k1": ["A||B"], "k2": ["C"]})
        b = pd.DataFrame({"k1": ["A"], "k2": ["B||C"]})
        r = run_delta(a, b, ["k1", "k2"], ["k1", "k2"])
        assert len(r.matched) == 0
        assert len(r.only_in_a) == 1 and len(r.only_in_b) == 1


class TestBlankCompositeKeys:
    def test_fully_blank_composite_key_is_missing_identifier(self):
        a = pd.DataFrame({"k1": ["", "E1"], "k2": ["", "X"]})
        b = pd.DataFrame({"k1": [""], "k2": [None]})
        r = run_delta(a, b, ["k1", "k2"], ["k1", "k2"])
        assert len(r.blank_keys_a) == 1 and len(r.blank_keys_b) == 1
        assert len(r.matched) == 0  # blank keys never match each other

    def test_key_completeness(self):
        df = pd.DataFrame({"a": ["1", "", "", "2"], "b": ["x", "y", None, ""]})
        assert key_completeness(df, ["a", "b"]).tolist() == ["complete", "partial", "blank", "partial"]

    def test_partial_keys_flagged_and_matched_by_default(self):
        a = pd.DataFrame({"emp": ["E1", "E2"], "org": ["", "ORG1"]})
        b = pd.DataFrame({"emp": ["E1", "E2"], "org": ["", "ORG1"]})
        r = run_delta(a, b, ["emp", "org"], ["emp", "org"])
        assert len(r.partial_keys_a) == 1 and len(r.partial_keys_b) == 1
        assert len(r.matched) == 2
        assert r.partial_key_policy == "flag"

    def test_partial_keys_excluded_in_strict_mode(self):
        a = pd.DataFrame({"emp": ["E1", "E2"], "org": ["", "ORG1"]})
        b = pd.DataFrame({"emp": ["E1", "E2"], "org": ["", "ORG1"]})
        r = run_delta(a, b, ["emp", "org"], ["emp", "org"], partial_key_policy="exclude")
        assert len(r.matched) == 1
        assert len(r.blank_keys_a) == 1 and r.blank_keys_a.iloc[0]["emp"] == "E1"
        assert len(r.partial_keys_a) == 1

    def test_single_column_keys_never_partial(self):
        a = pd.DataFrame({"id": ["1", ""]})
        r = run_delta(a, a.copy(), ["id"], ["id"])
        assert r.partial_keys_a.empty

    def test_invalid_policy_raises(self):
        a = pd.DataFrame({"id": ["1"]})
        with pytest.raises(ValueError):
            run_delta(a, a, ["id"], ["id"], partial_key_policy="ignore")
        with pytest.raises(ValueError):
            run_delta(a, a, ["id"], ["id"], duplicate_policy="drop")


class TestDuplicateQuarantine:
    def _frames(self):
        a = pd.DataFrame({"id": ["E1", "E1", "E2", "E3", "E4"],
                          "status": ["Active", "Inactive", "Active", "Active", "Active"]})
        b = pd.DataFrame({"id": ["E1", "E2", "E2", "E3", "E5"],
                          "status": ["Active", "Active", "Leave", "Leave", "Active"]})
        return a, b

    def test_keep_first_is_default_and_matches_first_row(self):
        a, b = self._frames()
        r = run_delta(a, b, ["id"], ["id"], ["status"], ["status"])
        assert r.duplicate_policy == "keep_first"
        assert len(r.matched) == 3  # E1, E2, E3
        assert r.quarantined_a.empty and r.quarantined_b.empty

    def test_quarantine_excludes_ambiguous_keys_from_matching(self):
        a, b = self._frames()
        r = run_delta(a, b, ["id"], ["id"], ["status"], ["status"], duplicate_policy="quarantine")
        assert r.matched["Source: id"].tolist() == ["E3"]
        assert set(r.quarantined_a["id"]) == {"E1", "E2"}
        assert set(r.quarantined_b["id"]) == {"E1", "E2"}
        # counterpart rows are quarantined too, not reported as one-sided
        assert r.only_in_a["id"].tolist() == ["E4"]
        assert r.only_in_b["id"].tolist() == ["E5"]
        # changed records only for E3
        assert r.changed["Key: id"].tolist() == ["E3"]

    def test_quarantine_still_reports_duplicates(self):
        a, b = self._frames()
        r = run_delta(a, b, ["id"], ["id"], duplicate_policy="quarantine")
        assert len(r.duplicates_a) == 2 and len(r.duplicates_b) == 2

    @pytest.mark.parametrize("policy", ["keep_first", "quarantine"])
    def test_every_source_row_accounted_for(self, policy):
        a, b = self._frames()
        a = pd.concat([a, pd.DataFrame({"id": ["", None], "status": ["x", "y"]})], ignore_index=True)
        r = run_delta(a, b, ["id"], ["id"], duplicate_policy=policy)
        assert _accounted_a(r) == r.total_a == len(a)


class TestRowTraceability:
    def test_row_numbers_align_with_outputs(self):
        a = pd.DataFrame({"id": ["E1", "", "E2", "E2", "E3"]})
        b = pd.DataFrame({"id": ["E3", "E9"]})
        r = run_delta(a, b, ["id"], ["id"])
        assert r.row_numbers["blank_keys_a"] == [2]
        assert r.row_numbers["duplicates_a"] == [3, 4]
        assert r.row_numbers["matched_a"] == [5]
        assert r.row_numbers["matched_b"] == [1]
        assert r.row_numbers["only_in_b"] == [2]
        assert len(r.row_numbers["only_in_a"]) == len(r.only_in_a)


class TestNamesAreNeverIdentity:
    def test_same_name_different_ids_not_matched(self):
        a = pd.DataFrame({"id": ["E1"], "name": ["Avery Example"]})
        b = pd.DataFrame({"id": ["E2"], "name": ["Avery Example"]})
        r = run_delta(a, b, ["id"], ["id"], ["name"], ["name"])
        assert len(r.matched) == 0
        assert len(r.only_in_a) == 1 and len(r.only_in_b) == 1


def test_display_key():
    assert display_key(["E1 ", "1001.0"]) == "E1 | 1001"
    assert display_key(["E1", None]) == "E1 | (blank)"


class TestStrictModeNeverMatchesAmbiguousIdentity:
    """Randomized check: under quarantine no matched key is ambiguous anywhere."""

    @pytest.mark.parametrize("seed", range(25))
    def test_property(self, seed):
        import random
        rng = random.Random(seed)
        pool = ["E1", "E2", "E3", "e1", " E2 ", "E3.0", "E4", "", "N/A", "E5|X", "E5"]
        a = pd.DataFrame({"id": [rng.choice(pool) for _ in range(30)],
                          "org": [rng.choice(["O1", "O2", ""]) for _ in range(30)]})
        b = pd.DataFrame({"id": [rng.choice(pool) for _ in range(30)],
                          "org": [rng.choice(["O1", "O2", ""]) for _ in range(30)]})
        r = run_delta(a, b, ["id", "org"], ["id", "org"],
                      duplicate_policy="quarantine", partial_key_policy="exclude")
        ka, kb = build_composite_key(a, ["id", "org"]), build_composite_key(b, ["id", "org"])
        matched = build_composite_key(
            pd.DataFrame({"id": r.matched["Source: id"], "org": r.matched["Source: org"]}), ["id", "org"])
        for k in matched:
            assert (ka == k).sum() == 1 and (kb == k).sum() == 1, k
        # nothing silently dropped
        for df, res_only, blank, quar in ((a, r.only_in_a, r.blank_keys_a, r.quarantined_a),
                                          (b, r.only_in_b, r.blank_keys_b, r.quarantined_b)):
            assert len(r.matched) + len(res_only) + len(blank) + len(quar) == len(df)


class TestLiteralBlankSentinel:
    """A literal '__BLANK__' value behaves like other null tokens ('NULL', 'N/A'):
    it is treated as a missing identifier and reported, never matched to a
    real identifier and never silently dropped."""

    def test_single_key_literal_is_missing_identifier(self):
        a = pd.DataFrame({"id": ["__BLANK__", "E1"]})
        b = pd.DataFrame({"id": ["E1", ""]})
        r = run_delta(a, b, ["id"], ["id"])
        assert r.blank_keys_a["id"].tolist() == ["__BLANK__"]
        assert len(r.matched) == 1

    def test_literal_never_matches_a_real_value(self):
        a = pd.DataFrame({"k1": ["__BLANK__"], "k2": ["X"]})
        b = pd.DataFrame({"k1": ["BLANK"], "k2": ["X"]})
        r = run_delta(a, b, ["k1", "k2"], ["k1", "k2"])
        assert len(r.matched) == 0

    def test_literal_part_is_partial_key_and_strict_mode_excludes_it(self):
        a = pd.DataFrame({"k1": ["E1"], "k2": ["__BLANK__"]})
        b = pd.DataFrame({"k1": ["E1"], "k2": [""]})
        r = run_delta(a, b, ["k1", "k2"], ["k1", "k2"], partial_key_policy="exclude")
        assert len(r.matched) == 0 and len(r.partial_keys_a) == 1
