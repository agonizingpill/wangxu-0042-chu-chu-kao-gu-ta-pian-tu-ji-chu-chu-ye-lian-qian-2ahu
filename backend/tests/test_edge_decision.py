"""Decision rules for damaged-edge range tests need no database."""
import pytest

from core.errors import DomainError
from domain import edge_decision as ed


def thresholds():
    # Ring-like reference envelope: strokes 12..14, roundness .80..88, spacing 6.0..6.6, forks 1..2
    return {
        "strokes": ed.Threshold("strokes", 12, 14),
        "roundness": ed.Threshold("roundness", 0.80, 0.88),
        "spacing_mm": ed.Threshold("spacing_mm", 6.0, 6.6),
        "forks": ed.Threshold("forks", 1, 2),
    }


def intervals(strokes=(12, 14), roundness=(0.80, 0.88), spacing=(6.0, 6.6), forks=(1, 2)):
    return {
        "strokes": ed.Interval(*strokes, integral=True),
        "roundness": ed.Interval(*roundness),
        "spacing_mm": ed.Interval(*spacing),
        "forks": ed.Interval(*forks, integral=True),
    }


MINUTES = {"strokes": 10, "roundness": 5, "spacing_mm": 20, "forks": 8}


def test_all_ranges_inside_envelope_is_eligible():
    decision = ed.judge_initial(intervals(), thresholds(), MINUTES)
    assert decision.state == "eligible"
    assert decision.candidate is None
    assert all(v.passes and v.pass_ratio == 1 for v in decision.verdicts)


def test_partial_overlap_picks_remeasure_by_pass_share_then_minutes():
    # strokes 12..16: 12,13,14 pass (3/5); spacing 6.0..8.0 continuous: 2 endpoint values, half passes
    data = intervals(strokes=(12, 16), spacing=(6.0, 8.0))
    decision = ed.judge_initial(data, thresholds(), MINUTES)
    assert decision.state == "remeasuring"
    # strokes 0.6 share beats spacing 0.5 share even though spacing is unrelated to minutes
    assert decision.candidate.feature == "strokes"
    assert decision.candidate.pass_ratio == pytest.approx(0.6)
    assert [c.feature for c in decision.candidates_ranked] == ["strokes", "spacing_mm"]


def test_lower_minutes_wins_tie_in_pass_share():
    # spacing 6.0..7.2 -> lo passes, hi fails -> 0.5; strokes 12..18 -> 12,13,14 pass = 3/7
    data = intervals(strokes=(12, 18), spacing=(6.0, 7.2))
    expensive_strokes = {**MINUTES, "strokes": 99}
    decision = ed.judge_initial(data, thresholds(), expensive_strokes)
    assert decision.candidate.feature == "spacing_mm"  # 0.5 > 3/7 regardless of minutes
    # genuine tie: spacing 6.0..7.2 (0.5), forks 0..3 integral -> 1,2 pass = 2/4 = 0.5
    data = intervals(strokes=(12, 14), spacing=(6.0, 7.2), forks=(0, 3))
    decision = ed.judge_initial(data, thresholds(), MINUTES)
    assert decision.candidate.feature == "forks"  # forks 8 min < spacing 20 min at equal 0.5 ratio
    assert decision.candidate.pass_ratio == pytest.approx(0.5)


def test_no_overlap_anywhere_goes_manual():
    # every failing feature sits wholly outside the envelope
    data = intervals(
        strokes=(20, 24), roundness=(0.10, 0.20), spacing=(40, 44), forks=(9, 12),
    )
    decision = ed.judge_initial(data, thresholds(), MINUTES)
    assert decision.state == "manual"
    assert decision.candidate is None
    assert all(v.pass_ratio == 0 for v in decision.verdicts)


def test_passing_features_are_not_remeasure_candidates():
    data = intervals(roundness=(0.50, 0.70))  # fully below threshold, zero overlap
    decision = ed.judge_initial(data, thresholds(), MINUTES)
    assert decision.state == "manual"
    assert decision.candidates_ranked == ()


def test_rejudge_passing_point_with_other_ranges_still_bad_goes_manual():
    data = intervals(strokes=(12, 16), spacing=(6.0, 8.0))
    decision = ed.rejudge_with_point("strokes", 13, data, thresholds())
    assert decision.state == "manual"
    assert "another reading range" in decision.reason


def test_rejudge_passing_point_when_all_else_passes_is_eligible():
    data = intervals(strokes=(12, 16))
    decision = ed.rejudge_with_point("strokes", 14, data, thresholds())
    assert decision.state == "eligible"
    stroke_verdict = next(v for v in decision.verdicts if v.feature == "strokes")
    assert stroke_verdict.passes and stroke_verdict.passing_values == 1


def test_rejudge_point_outside_envelope_goes_manual():
    data = intervals(strokes=(12, 16))
    decision = ed.rejudge_with_point("strokes", 30, data, thresholds())
    assert decision.state == "manual"
    assert "outside the original threshold" in decision.reason


def test_integral_interval_rejects_fractional_bounds():
    with pytest.raises(DomainError):
        ed.Interval(12.5, 14, integral=True)


def test_inverted_range_rejected():
    with pytest.raises(DomainError):
        ed.Interval(8, 4)


def test_zero_is_allowed_for_counter_like_features():
    iv = ed.Interval(0, 3, integral=True)
    assert iv.values() == [0.0, 1.0, 2.0, 3.0]


def test_thresholds_built_from_reference_envelope():
    rows = [
        {"strokes": 13, "roundness": 0.84, "spacing_mm": 6.3, "forks": 1, "mark_group": "ring"},
        {"strokes": 12, "roundness": 0.81, "spacing_mm": 6.0, "forks": 2, "mark_group": "ring"},
        {"strokes": 14, "roundness": 0.87, "spacing_mm": 6.6, "forks": 1, "mark_group": "ring"},
    ]
    built = ed.build_thresholds(rows)
    assert (built["strokes"].lower, built["strokes"].upper) == (12, 14)
    assert (built["spacing_mm"].lower, built["spacing_mm"].upper) == (6.0, 6.6)


def test_empty_reference_tray_rejected():
    with pytest.raises(DomainError):
        ed.build_thresholds([])


def test_continuous_interval_uses_endpoints_for_share():
    iv = ed.Interval(6.0, 8.0)
    assert iv.values() == [6.0, 8.0]
    verdict = ed._verdict("spacing_mm", iv, ed.Threshold("spacing_mm", 6.0, 6.6))
    assert verdict.pass_ratio == 0.5
    assert verdict.total_values == 2
