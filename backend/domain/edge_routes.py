"""Range-only initial tests for damaged-edge rubbings and their one remeasure."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from core.jobs import JOB_FIELDS
from domain import edge_service, excavation_registry as reg, rubbing_catalog

router = APIRouter(prefix="/rubbings/{code}/edge-assessment", tags=["Damaged-edge range judgement"])


@router.put("", status_code=201)
def submit_initial(code: reg.Code, data: edge_service.EdgeTestInput,
                   _user=Depends(allow("operator", "admin"))):
    if data.code != code:
        raise DomainError(422, "Assessment code must match the rubbing in the path")
    with transaction() as conn:
        dossier = rubbing_catalog.fetch(conn, code, write=True)
        # A late initial test is only "late" if an assessment already exists; validation
        # errors must surface as 422 instead of being swallowed as a stale record.
        if conn.execute("SELECT 1 FROM edge_assessments WHERE code=%s", (code,)).fetchone():
            edge_service.record_late_initial(conn, code)
        edge_service.open_assessment(conn, dossier, data)
        result = edge_service.detail(conn, code)
        if result["assessment"]["remeasure_job"] is not None:
            result["job"] = conn.execute(
                f"SELECT {JOB_FIELDS} FROM jobs WHERE id=%s",
                (result["assessment"]["remeasure_job"],),
            ).fetchone()
        return result


@router.get("")
def read(code: reg.Code, _user=Depends(allow())):
    with transaction() as conn:
        return edge_service.detail(conn, code)


@router.post("/remeasure", status_code=201)
def report_remeasure(code: reg.Code, body: edge_service.RemeasureResult,
                     _user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        assessment = edge_service.fetch(conn, code, write=True)
        edge_service.apply_remeasure(
            conn, code, assessment["remeasure_feature"], body.value,
        )
        return edge_service.detail(conn, code)


@router.post("/remeasure/retry", status_code=202)
def retry_work_order(code: reg.Code, _user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        edge_service.retry_dispatch(conn, code)
        return edge_service.detail(conn, code)
