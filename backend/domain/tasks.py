"""Dispatch excavation specific LDA comparison and damaged-edge remeasures."""
from core.errors import DomainError
from domain import edge_service
from domain.projection_service import score


def run(conn,kind,payload):
    if kind=="project_rubbing_glyph":
        return score(conn,payload["code"])
    if kind==edge_service.JOB_KIND:
        # The remeasure value is supplied by the bench; a queued order only records that
        # the single permitted remeasure remains open, it never invents a reading.
        return {
            "code": payload["code"],
            "feature": payload["feature"],
            "status": "awaiting_bench_reading",
        }
    raise DomainError(422,"Unknown source rubbing task")
