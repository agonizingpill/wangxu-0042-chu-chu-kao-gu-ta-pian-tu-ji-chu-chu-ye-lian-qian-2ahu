"""Range-only initial judgement for damaged-edge rubbings and the single remeasure choice.

The original threshold for one measured feature is the envelope observed on the reference
descriptors of the same excavation and the original imprint's mark group.  An initial test
reports an inclusive reading range per feature instead of a point; the rubbing may only move
on to joint signing when every value inside every range is covered by that envelope.

Nothing in this module touches the database so the whole decision can be unit tested.
"""
from dataclasses import dataclass, field
from typing import Any

from core.errors import DomainError

FEATURES = ("strokes", "roundness", "spacing_mm", "forks")
INTEGRAL = frozenset(("strokes", "forks"))


@dataclass(frozen=True)
class Interval:
    lo: float
    hi: float
    integral: bool = False

    def __post_init__(self):
        if self.hi < self.lo:
            raise DomainError(422, "Reading range lower bound cannot exceed its upper bound")
        if self.integral and (self.lo != int(self.lo) or self.hi != int(self.hi)):
            raise DomainError(422, "Integral readings require whole-number range bounds")

    def values(self) -> list[float]:
        if self.integral:
            return [float(v) for v in range(int(self.lo), int(self.hi) + 1)]
        return [self.lo, self.hi]


@dataclass(frozen=True)
class Threshold:
    feature: str
    lower: float
    upper: float

    def covers(self, value: float) -> bool:
        return self.lower <= value <= self.upper


@dataclass(frozen=True)
class FeatureVerdict:
    feature: str
    lower: float
    upper: float
    threshold_lower: float
    threshold_upper: float
    passes: bool
    pass_ratio: float
    passing_values: int
    total_values: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "feature": self.feature,
            "range": {"lower": self.lower, "upper": self.upper},
            "threshold": {"lower": self.threshold_lower, "upper": self.threshold_upper},
            "passes": self.passes,
            "pass_ratio": round(self.pass_ratio, 6),
            "passing_values": self.passing_values,
            "total_values": self.total_values,
        }


@dataclass(frozen=True)
class Candidate:
    feature: str
    pass_ratio: float
    minutes: float
    threshold_lower: float
    threshold_upper: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "feature": self.feature,
            "pass_ratio": round(self.pass_ratio, 6),
            "remeasure_minutes": self.minutes,
            "passing_window": {"lower": self.threshold_lower, "upper": self.threshold_upper},
        }


@dataclass(frozen=True)
class InitialDecision:
    state: str
    verdicts: tuple[FeatureVerdict, ...]
    candidate: Candidate | None = None
    reason: str = ""
    candidates_ranked: tuple[Candidate, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "reason": self.reason,
            "verdicts": [v.as_dict() for v in self.verdicts],
            "candidate": self.candidate.as_dict() if self.candidate else None,
            "candidates_ranked": [c.as_dict() for c in self.candidates_ranked],
        }


def build_thresholds(reference_rows: list[dict[str, Any]]) -> dict[str, Threshold]:
    """Threshold envelope from the same-group reference tray of the excavation."""
    if not reference_rows:
        raise DomainError(409, "No reference descriptors establish the original threshold")
    thresholds: dict[str, Threshold] = {}
    for feature in FEATURES:
        readings = [float(row[feature]) for row in reference_rows]
        thresholds[feature] = Threshold(feature, min(readings), max(readings))
    return thresholds


def _verdict(feature: str, interval: Interval, threshold: Threshold) -> FeatureVerdict:
    values = interval.values()
    passing = [v for v in values if threshold.covers(v)]
    ratio = len(passing) / len(values)
    return FeatureVerdict(
        feature=feature,
        lower=interval.lo,
        upper=interval.hi,
        threshold_lower=threshold.lower,
        threshold_upper=threshold.upper,
        passes=len(passing) == len(values),
        pass_ratio=ratio,
        passing_values=len(passing),
        total_values=len(values),
    )


def judge_initial(
    ranges: dict[str, Interval],
    thresholds: dict[str, Threshold],
    minutes: dict[str, float],
) -> InitialDecision:
    """Rule on a range-only initial test and pick at most one remeasure candidate."""
    verdicts = tuple(_verdict(feature, ranges[feature], thresholds[feature]) for feature in FEATURES)
    if all(v.passes for v in verdicts):
        return InitialDecision(
            state="eligible",
            verdicts=verdicts,
            reason="Every reading range stays inside the original threshold envelope",
        )

    failing = [v for v in verdicts if not v.passes]
    candidates = [
        Candidate(
            feature=v.feature,
            pass_ratio=v.pass_ratio,
            minutes=minutes[v.feature],
            threshold_lower=v.threshold_lower,
            threshold_upper=v.threshold_upper,
        )
        for v in failing
        if v.pass_ratio > 0
    ]
    # Higher share of the original range that can pass first, then the cheaper remeasure.
    ranked = tuple(sorted(candidates, key=lambda c: (-c.pass_ratio, c.minutes, c.feature)))
    if not ranked:
        return InitialDecision(
            state="manual",
            verdicts=verdicts,
            reason="No failing feature has any reading inside the original threshold; no single remeasure can pass",
            candidates_ranked=ranked,
        )
    chosen = ranked[0]
    return InitialDecision(
        state="remeasuring",
        verdicts=verdicts,
        candidate=chosen,
        reason=(
            f"Remeasure {chosen.feature}: {chosen.pass_ratio:.3f} of its initial range can pass "
            f"at a cost of {chosen.minutes:g} minutes, the best pass-share to effort trade-off"
        ),
        candidates_ranked=ranked,
    )


def rejudge_with_point(
    feature: str,
    value: float,
    ranges: dict[str, Interval],
    thresholds: dict[str, Threshold],
) -> InitialDecision:
    """Re-run the initial judgement after replacing one range by its remeasured point."""
    threshold = thresholds[feature]
    if not threshold.covers(value):
        return InitialDecision(
            state="manual",
            verdicts=tuple(
                _verdict(name, ranges[name], thresholds[name]) for name in FEATURES
            ),
            reason=(
                f"Remeasured {feature}={value:g} still falls outside the original threshold "
                f"[{threshold.lower:g}, {threshold.upper:g}]"
            ),
        )
    point = Interval(value, value, integral=feature in INTEGRAL)
    merged = dict(ranges)
    merged[feature] = point
    verdicts = tuple(_verdict(name, merged[name], thresholds[name]) for name in FEATURES)
    if all(v.passes for v in verdicts):
        return InitialDecision(
            state="eligible",
            verdicts=verdicts,
            reason=f"Remeasured {feature}={value:g} passes and every other range still passes",
        )
    return InitialDecision(
        state="manual",
        verdicts=verdicts,
        reason="The remeasured point passes but another reading range still breaches the original threshold",
    )
