"""HTTP behaviour of the damaged-edge assessment endpoints with auth overridden."""
import pytest
from fastapi.testclient import TestClient

import main
import core.bootstrap as bootstrap
import core.db as db
from core.access import identity
from domain import edge_routes, joint_routes, rubbing_routes
from main import app

from fakes import FakeConn, FakeStore, payload, seed_store


class _Ctx:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self.connection

    def __exit__(self, *exc):
        return False


@pytest.fixture
def client(monkeypatch):
    store = FakeStore()
    seed_store(store)
    connection = FakeConn(store)
    monkeypatch.setattr(db, "transaction", lambda: _Ctx(connection))
    for module in (edge_routes, rubbing_routes, joint_routes):
        monkeypatch.setattr(module, "transaction", lambda: _Ctx(connection))
    monkeypatch.setattr(bootstrap, "migrate", lambda: None)
    monkeypatch.setattr(main, "migrate", lambda: None)
    app.dependency_overrides[identity] = lambda: {
        "id": 1, "username": "operator", "role": "operator",
    }
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


BASE = "/rubbings/PHOTO-E1/edge-assessment"


def test_full_remeasure_lifecycle_over_http(client):
    created = client.put(BASE, json=payload(strokes={"lower": 12, "upper": 16}))
    assert created.status_code == 201
    body = created.json()
    assert body["assessment"]["state"] == "remeasuring"
    assert body["assessment"]["remeasure_feature"] == "strokes"
    assert body["job"]["kind"] == "remeasure_edge_feature"
    # The choice rationale is queryable: which feature, why, and what passes.
    rationale = body["assessment"]["rationale"]
    assert rationale["candidate"]["feature"] == "strokes"
    assert rationale["candidate"]["passing_window"] == {"lower": 12, "upper": 14}

    read_back = client.get(BASE)
    assert read_back.status_code == 200
    assert read_back.json()["assessment"]["code"] == "PHOTO-E1"

    reported = client.post(f"{BASE}/remeasure", json={"value": 13})
    assert reported.status_code == 201
    assert reported.json()["assessment"]["state"] == "eligible"

    # No further remeasure is accepted after the assessment closed.
    again = client.post(f"{BASE}/remeasure", json={"value": 13})
    assert again.status_code == 409


def test_duplicate_initial_test_is_rejected_and_logged_stale(client):
    first = client.put(BASE, json=payload(strokes={"lower": 12, "upper": 16}))
    assert first.status_code == 201
    duplicate = client.put(BASE, json=payload())
    assert duplicate.status_code == 409
    log = client.get(BASE).json()["judgement_log"]
    assert any(entry["stage"] == "stale" and entry["verdict"]["rejected"] for entry in log)


def test_manual_verdict_when_no_feature_can_pass(client):
    response = client.put(BASE, json=payload(
        strokes={"lower": 20, "upper": 24}, roundness={"lower": 0.10, "upper": 0.20},
        spacing_mm={"lower": 40, "upper": 44}, forks={"lower": 9, "upper": 12},
    ))
    assert response.status_code == 201
    assert response.json()["assessment"]["state"] == "manual"
    assert response.json()["job"] is None


def test_retry_endpoint_does_not_open_a_second_queued_order(client):
    client.put(BASE, json=payload(strokes={"lower": 12, "upper": 16}))
    refused = client.post(f"{BASE}/remeasure/retry")
    assert refused.status_code == 409  # the existing order is still queued


def test_path_and_body_code_mismatch_rejected(client):
    body = payload()
    body["code"] = "PHOTO-OTHER"
    response = client.put(BASE, json=body)
    assert response.status_code == 422


def test_missing_ranges_rejected_by_schema(client):
    body = payload()
    del body["ranges"]["forks"]
    response = client.put(BASE, json=body)
    assert response.status_code == 422


def test_unknown_rubbing_returns_404(client):
    response = client.get("/rubbings/NO-SUCH/edge-assessment")
    assert response.status_code == 404


def test_viewer_role_is_forbidden_from_submitting(client):
    app.dependency_overrides[identity] = lambda: {
        "id": 3, "username": "viewer", "role": "viewer",
    }
    response = client.put(BASE, json=payload())
    assert response.status_code == 403
