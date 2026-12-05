"""Persist damaged-edge assessments, dispatch one remeasure and re-judge on its result."""
from typing import Annotated

from pydantic import BaseModel, Field
from psycopg.types.json import Jsonb

from core.errors import DomainError
from core.jobs import enqueue
from domain import edge_decision as ed
from domain import excavation_registry as reg
from domain import mark_library

FEATURES = ed.FEATURES
JOB_KIND = "remeasure_edge_feature"
# Bounds mirror mark_library.Glyph so range readings never exceed a valid descriptor.
# Each entry is (lower, lower_inclusive, upper, upper_inclusive).
BOUNDS = {
    "strokes": (1, True, 60, True),
    "roundness": (0, True, 1, True),
    "spacing_mm": (0, False, 200, True),
    "forks": (0, True, 24, True),
}


def _check_bounds(feature: str, value: float) -> None:
    lower, lo_inclusive, upper, hi_inclusive = BOUNDS[feature]
    lo_ok = value >= lower if lo_inclusive else value > lower
    hi_ok = upper is None or value <= upper if hi_inclusive else value < upper
    if not lo_ok or not hi_ok:
        raise DomainError(422, f"{feature} reading {value:g} is outside its valid bounds")


class RangeInput(BaseModel):
    lower: float
    upper: float


class EdgeTestInput(BaseModel):
    code: reg.Code
    ranges: dict[str, RangeInput]
    remeasure_minutes: dict[str, Annotated[float, Field(gt=0)]]

    def normalized(self) -> tuple[dict[str, ed.Interval], dict[str, float]]:
        unknown = (set(self.ranges) | set(self.remeasure_minutes)) - set(FEATURES)
        if unknown:
            raise DomainError(422, f"Unknown measured feature: {sorted(unknown)[0]}")
        missing = [name for name in FEATURES if name not in self.ranges or name not in self.remeasure_minutes]
        if missing:
            raise DomainError(422, f"Missing reading range or remeasure estimate for {missing[0]}")
        intervals: dict[str, ed.Interval] = {}
        for name in FEATURES:
            band = self.ranges[name]
            _check_bounds(name, band.lower)
            _check_bounds(name, band.upper)
            intervals[name] = ed.Interval(
                band.lower, band.upper, integral=name in ed.INTEGRAL,
            )
        return intervals, dict(self.remeasure_minutes)


class RemeasureResult(BaseModel):
    value: float


def fetch(conn, code: str, *, write: bool = False) -> dict:
    lock = " FOR UPDATE" if write else " FOR SHARE"
    row = conn.execute("SELECT * FROM edge_assessments WHERE code=%s" + lock, (code,)).fetchone()
    if row is None:
        raise DomainError(404, "Damaged-edge assessment not found")
    return row


def _reference_rows(conn, dossier) -> list[dict]:
    original = reg.source(conn, dossier["original"])
    rows = [
        row for row in mark_library.samples(conn, dossier["site"])
        if row["mark_group"] == original["mark_group"]
    ]
    mark_library.require_classes(mark_library.samples(conn, dossier["site"]))
    return rows


def _thresholds_json(thresholds: dict[str, ed.Threshold]) -> dict:
    return {
        name: {"lower": t.lower, "upper": t.upper}
        for name, t in thresholds.items()
    }


def _ranges_json(intervals: dict[str, ed.Interval]) -> dict:
    return {
        name: {"lower": iv.lo, "upper": iv.hi, "integral": iv.integral}
        for name, iv in intervals.items()
    }


def _log(conn, code: str, stage: str, verdict: dict) -> None:
    conn.execute(
        "INSERT INTO edge_judgement_log(assessment,stage,verdict) VALUES (%s,%s,%s)",
        (code, stage, Jsonb(verdict)),
    )


def _ensure_no_assessment(conn, code: str) -> None:
    if conn.execute("SELECT 1 FROM edge_assessments WHERE code=%s", (code,)).fetchone():
        raise DomainError(409, "An initial range test for this rubbing was already recorded")


def open_assessment(conn, dossier, data: EdgeTestInput) -> dict:
    intervals, minutes = data.normalized()
    _ensure_no_assessment(conn, data.code)
    thresholds = ed.build_thresholds(_reference_rows(conn, dossier))
    decision = ed.judge_initial(intervals, thresholds, minutes)

    job_id = None
    if decision.state == "remeasuring":
        job = enqueue(conn, JOB_KIND, {"code": data.code, "feature": decision.candidate.feature})
        job_id = job["id"]

    row = conn.execute(
        "INSERT INTO edge_assessments(code,original,site,state,initial_ranges,thresholds,"
        "remeasure_feature,remeasure_job,rationale) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (
            data.code, dossier["original"], dossier["site"], decision.state,
            Jsonb(_ranges_json(intervals)), Jsonb(_thresholds_json(thresholds)),
            decision.candidate.feature if decision.candidate else None,
            job_id, Jsonb(decision.as_dict()),
        ),
    ).fetchone()
    for name in FEATURES:
        conn.execute(
            "INSERT INTO edge_remeasure_estimates(assessment,feature,minutes) VALUES (%s,%s,%s)",
            (data.code, name, minutes[name]),
        )
    _log(conn, data.code, "initial", decision.as_dict())
    if decision.state == "remeasuring":
        _log(conn, data.code, "dispatch", {
            "feature": decision.candidate.feature,
            "job_id": job_id,
            "why": decision.reason,
            "candidates_ranked": [c.as_dict() for c in decision.candidates_ranked],
        })
    return row


def record_late_initial(conn, code: str) -> None:
    """A second/late initial test is never authoritative and is logged as stale."""
    assessment = fetch(conn, code)
    _log(conn, code, "stale", {
        "rejected": True,
        "reason": "Late initial range test arrived after the judgement moved on",
        "state": assessment["state"],
    })
    raise DomainError(409, "The initial judgement is closed; late range tests are discarded")


def _restore_ranges(stored: dict) -> dict[str, ed.Interval]:
    return {
        name: ed.Interval(band["lower"], band["upper"], integral=band.get("integral", name in ed.INTEGRAL))
        for name, band in stored.items()
    }


def _restore_thresholds(stored: dict) -> dict[str, ed.Threshold]:
    return {
        name: ed.Threshold(name, band["lower"], band["upper"])
        for name, band in stored.items()
    }


def apply_remeasure(conn, code: str, feature: str, value: float) -> dict:
    assessment = fetch(conn, code, write=True)
    if assessment["state"] != "remeasuring":
        raise DomainError(409, "This assessment is not awaiting a remeasure result")
    if feature != assessment["remeasure_feature"]:
        raise DomainError(409, "Only the single dispatched feature may be remeasured")
    if feature in ed.INTEGRAL and value != int(value):
        raise DomainError(422, f"{feature} requires a whole-number remeasure value")
    _check_bounds(feature, value)

    ranges = _restore_ranges(assessment["initial_ranges"])
    thresholds = _restore_thresholds(assessment["thresholds"])
    decision = ed.rejudge_with_point(feature, float(value), ranges, thresholds)

    row = conn.execute(
        "UPDATE edge_assessments SET state=%s, remeasure_value=%s, rationale=%s, updated_at=now() "
        "WHERE code=%s RETURNING *",
        (decision.state, float(value), Jsonb(decision.as_dict()), code),
    ).fetchone()
    _log(conn, code, "remeasure", {
        "feature": feature,
        "value": float(value),
        **decision.as_dict(),
    })
    return row


def retry_dispatch(conn, code: str) -> dict:
    """Re-queue the same remeasure without opening a second work order."""
    assessment = fetch(conn, code, write=True)
    if assessment["state"] != "remeasuring":
        raise DomainError(409, "Only an assessment awaiting remeasure can retry its work order")
    existing = conn.execute("SELECT id,status FROM jobs WHERE id=%s", (assessment["remeasure_job"],)).fetchone()
    if existing is not None and existing["status"] == "queued":
        raise DomainError(409, "The remeasure work order is already queued")
    job = enqueue(conn, JOB_KIND, {"code": code, "feature": assessment["remeasure_feature"]})
    _log(conn, code, "dispatch", {
        "feature": assessment["remeasure_feature"],
        "job_id": job["id"],
        "retry": True,
        "previous_job_id": assessment["remeasure_job"],
    })
    return conn.execute(
        "UPDATE edge_assessments SET remeasure_job=%s, updated_at=now() WHERE code=%s RETURNING *",
        (job["id"], code),
    ).fetchone()


def detail(conn, code: str) -> dict:
    assessment = fetch(conn, code)
    estimates = conn.execute(
        "SELECT feature,minutes FROM edge_remeasure_estimates WHERE assessment=%s ORDER BY feature",
        (code,),
    ).fetchall()
    log_rows = conn.execute(
        "SELECT stage,verdict,happened_at FROM edge_judgement_log WHERE assessment=%s ORDER BY id",
        (code,),
    ).fetchall()
    job = None
    if assessment["remeasure_job"] is not None:
        job = conn.execute(
            "SELECT id,kind,status,error FROM jobs WHERE id=%s", (assessment["remeasure_job"],),
        ).fetchone()
    return {
        "assessment": assessment,
        "remeasure_minutes": estimates,
        "job": job,
        "judgement_log": log_rows,
    }
