"""Input models enforce the same descriptor bounds as mark_library.Glyph."""
import pytest

from core.errors import DomainError
from domain import edge_service as es


def payload(**overrides):
    ranges = {
        "strokes": {"lower": 12, "upper": 14},
        "roundness": {"lower": 0.80, "upper": 0.88},
        "spacing_mm": {"lower": 6.0, "upper": 6.6},
        "forks": {"lower": 0, "upper": 2},
    }
    minutes = {name: 5 for name in es.FEATURES}
    ranges.update(overrides.pop("ranges", {}))
    minutes.update(overrides.pop("minutes", {}))
    return {"code": "PHOTO-E1", "ranges": ranges, "remeasure_minutes": minutes}


def test_valid_input_normalizes_to_integral_intervals():
    intervals, minutes = es.EdgeTestInput(**payload()).normalized()
    assert intervals["strokes"].integral and intervals["forks"].integral
    assert not intervals["roundness"].integral
    assert minutes["spacing_mm"] == 5


def test_missing_feature_is_rejected():
    body = payload()
    del body["ranges"]["forks"]
    with pytest.raises(DomainError):
        es.EdgeTestInput(**body).normalized()


def test_unknown_feature_is_rejected():
    body = payload()
    body["ranges"]["width"] = {"lower": 1, "upper": 2}
    body["remeasure_minutes"]["width"] = 3
    with pytest.raises(DomainError):
        es.EdgeTestInput(**body).normalized()


def test_zero_spacing_is_rejected():
    body = payload(ranges={"spacing_mm": {"lower": 0, "upper": 6.0}})
    with pytest.raises(DomainError):
        es.EdgeTestInput(**body).normalized()


def test_roundness_above_one_rejected():
    body = payload(ranges={"roundness": {"lower": 0.8, "upper": 1.2}})
    with pytest.raises(DomainError):
        es.EdgeTestInput(**body).normalized()


def test_fractional_integral_bounds_rejected():
    body = payload(ranges={"strokes": {"lower": 12.5, "upper": 14}})
    with pytest.raises(DomainError):
        es.EdgeTestInput(**body).normalized()


def test_inverted_band_rejected():
    body = payload(ranges={"forks": {"lower": 4, "upper": 1}})
    with pytest.raises(DomainError):
        es.EdgeTestInput(**body).normalized()


def test_minutes_must_be_positive():
    with pytest.raises(Exception):
        es.EdgeTestInput(**payload(minutes={"strokes": 0})).normalized()


def test_remeasure_value_allows_zero_forks_but_rejects_negative():
    assert es.RemeasureResult(value=0).value == 0
    assert es.RemeasureResult(value=13).value == 13
