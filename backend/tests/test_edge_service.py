"""End-to-end state-machine tests for edge_service against an in-memory connection.

The fake connection implements exactly the SQL shapes the service layer uses, while the
real decision, state-machine and dispatch code runs unchanged.
"""
import pytest

import core.db as db
from core.errors import DomainError
from domain import edge_decision as ed
from domain import edge_service as es

from fakes import FakeConn, FakeStore, payload, seed_store


class _Ctx:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self.connection

    def __exit__(self, *exc):
        return False


@pytest.fixture
def conn(monkeypatch):
    store = FakeStore()
    connection = FakeConn(store)
    seed_store(store)
    monkeypatch.setattr(db, "transaction", lambda: _Ctx(connection))
    return connection


def dossier(conn):
    return conn.execute("SELECT * FROM rubbing_dossiers WHERE code=%s", ("PHOTO-E1",)).fetchone()


def test_eligible_flow_opens_no_work_order(conn):
    row = es.open_assessment(conn, dossier(conn), es.EdgeTestInput(**payload()))
    assert row["state"] == "eligible"
    assert row["remeasure_job"] is None
    detail = es.detail(conn, "PHOTO-E1")
    assert {r["feature"] for r in detail["remeasure_minutes"]} == set(ed.FEATURES)
    assert detail["job"] is None
    assert detail["judgement_log"][0]["stage"] == "initial"


def test_remeasure_dispatch_creates_one_job_and_retry_reuses_feature(conn):
    row = es.open_assessment(
        conn, dossier(conn),
        es.EdgeTestInput(**payload(
            strokes={"lower": 12, "upper": 16},
            spacing_mm={"lower": 6.0, "upper": 8.0},
        )),
    )
    assert row["state"] == "remeasuring"
    assert row["remeasure_feature"] == "strokes"
    first_job = row["remeasure_job"]

    with pytest.raises(DomainError):
        es.retry_dispatch(conn, "PHOTO-E1")
    conn.store.tables["jobs"][first_job]["status"] = "failed"
    retried = es.retry_dispatch(conn, "PHOTO-E1")
    assert retried["remeasure_job"] != first_job
    assert len(conn.store.tables["jobs"]) == 2
    dispatch_logs = [r for r in es.detail(conn, "PHOTO-E1")["judgement_log"]
                     if r["stage"] == "dispatch"]
    assert dispatch_logs[-1]["verdict"]["retry"] is True


def test_remeasure_value_that_passes_with_other_bad_range_goes_manual(conn):
    es.open_assessment(
        conn, dossier(conn),
        es.EdgeTestInput(**payload(
            strokes={"lower": 12, "upper": 16},
            spacing_mm={"lower": 6.0, "upper": 8.0},
        )),
    )
    row = es.apply_remeasure(conn, "PHOTO-E1", "strokes", 13)
    assert row["state"] == "manual"
    detail = es.detail(conn, "PHOTO-E1")
    assert detail["assessment"]["remeasure_value"] == 13
    assert [r["stage"] for r in detail["judgement_log"]] == ["initial", "dispatch", "remeasure"]


def test_remeasure_value_inside_threshold_completes_eligible(conn):
    es.open_assessment(
        conn, dossier(conn),
        es.EdgeTestInput(**payload(strokes={"lower": 12, "upper": 16})),
    )
    row = es.apply_remeasure(conn, "PHOTO-E1", "strokes", 13)
    assert row["state"] == "eligible"
    with pytest.raises(DomainError):
        es.apply_remeasure(conn, "PHOTO-E1", "strokes", 13)


def test_remeasure_value_outside_threshold_goes_manual(conn):
    es.open_assessment(
        conn, dossier(conn),
        es.EdgeTestInput(**payload(strokes={"lower": 12, "upper": 16})),
    )
    row = es.apply_remeasure(conn, "PHOTO-E1", "strokes", 20)
    assert row["state"] == "manual"


def test_zero_overlap_goes_manual_without_job(conn):
    row = es.open_assessment(
        conn, dossier(conn),
        es.EdgeTestInput(**payload(
            strokes={"lower": 20, "upper": 24}, roundness={"lower": 0.10, "upper": 0.20},
            spacing_mm={"lower": 40, "upper": 44}, forks={"lower": 9, "upper": 12},
        )),
    )
    assert row["state"] == "manual"
    assert row["remeasure_job"] is None
    assert not conn.store.tables["jobs"]


def test_late_initial_test_is_rejected_and_logged_stale(conn):
    es.open_assessment(
        conn, dossier(conn),
        es.EdgeTestInput(**payload(strokes={"lower": 12, "upper": 16})),
    )
    with pytest.raises(DomainError) as exc:
        es.record_late_initial(conn, "PHOTO-E1")
    assert exc.value.status == 409
    detail = es.detail(conn, "PHOTO-E1")
    stale = [r for r in detail["judgement_log"] if r["stage"] == "stale"]
    assert len(stale) == 1 and stale[0]["verdict"]["rejected"] is True
    assert detail["assessment"]["initial_ranges"]["strokes"]["upper"] == 16


def test_wrong_feature_remeasure_refused(conn):
    es.open_assessment(
        conn, dossier(conn),
        es.EdgeTestInput(**payload(strokes={"lower": 12, "upper": 16})),
    )
    with pytest.raises(DomainError):
        es.apply_remeasure(conn, "PHOTO-E1", "forks", 1)


def test_fractional_value_refused_for_integral_feature(conn):
    es.open_assessment(
        conn, dossier(conn),
        es.EdgeTestInput(**payload(strokes={"lower": 12, "upper": 16})),
    )
    with pytest.raises(DomainError):
        es.apply_remeasure(conn, "PHOTO-E1", "strokes", 13.5)


def test_detail_explains_choice_and_passing_window(conn):
    es.open_assessment(
        conn, dossier(conn),
        es.EdgeTestInput(**payload(
            strokes={"lower": 12, "upper": 16},
            spacing_mm={"lower": 6.0, "upper": 8.0},
        )),
    )
    detail = es.detail(conn, "PHOTO-E1")
    rationale = detail["assessment"]["rationale"]
    assert rationale["candidate"]["feature"] == "strokes"
    assert rationale["candidate"]["passing_window"] == {"lower": 12, "upper": 14}
    assert [c["feature"] for c in rationale["candidates_ranked"]] == ["strokes", "spacing_mm"]
    assert detail["job"]["kind"] == es.JOB_KIND


def test_rejudge_uses_thresholds_frozen_at_initial_test(conn):
    es.open_assessment(
        conn, dossier(conn),
        es.EdgeTestInput(**payload(strokes={"lower": 12, "upper": 16})),
    )
    # The reference tray drifts after the initial test; the stored threshold must win.
    for row in conn.store.tables["known_mark_descriptors"].values():
        if row["mark_group"] == "ring":
            row["strokes"] = 20
    row = es.apply_remeasure(conn, "PHOTO-E1", "strokes", 13)
    assert row["state"] == "eligible"  # 13 still passes the frozen 12..14 envelope
    frozen = es.detail(conn, "PHOTO-E1")["assessment"]["thresholds"]["strokes"]
    assert frozen == {"lower": 12, "upper": 14}
