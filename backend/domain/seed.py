"""Two mock excavations with different original seals and graphics."""
from psycopg.types.json import Jsonb

GROUPS=(("wedge",7,.26,3.0,4),("ring",13,.84,6.3,1),("meander",22,.49,10.0,6))


def seed(conn):
    conn.execute(
        "INSERT INTO excavation_sites(code,site_label,sending_museum,receiving_museum) "
        "VALUES ('SITE-N12','North bank opening','North Bank Depot','Shale Museum'),"
        "('SITE-S22','South ridge trench','South Field Store','Shale Museum') ON CONFLICT DO NOTHING"
    )
    for site,grid,original,seal,label in (("SITE-N12","GRID-C7","STAMP-N7","SEAL-N7","ring"),
                                           ("SITE-S22","GRID-H9","STAMP-S9","SEAL-S9","wedge")):
        conn.execute("INSERT INTO findspots(site,code,grid_label) VALUES (%s,%s,'Square and layer reference') "
                     "ON CONFLICT DO NOTHING",(site,grid))
        conn.execute(
            "INSERT INTO source_imprints(code,site,findspot,source_seal,mark_group) "
            "VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",(original,site,grid,seal,label),
        )
    for group,strokes,roundness,spacing,forks in GROUPS:
        for i in range(8):
            conn.execute(
                "INSERT INTO known_mark_descriptors(ref,site,mark_group,strokes,roundness,spacing_mm,forks) "
                "VALUES (%s,'SITE-N12',%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (f"REG-{group.upper()}-{i+1}",group,strokes+(i%3-1),roundness+(i%5-2)*.017,
                 spacing+(i*3%7-3)*.11,max(0,forks+(i*5%4-1))),
            )
    # A damaged-edge rubbing whose strokes range partly exceeds the ring envelope,
    # so the initial range judgement opens a single remeasure work order.
    conn.execute(
        "INSERT INTO rubbing_dossiers(code,original,site,findspot,cabinet_ref,photo_digest,"
        "strokes,roundness,spacing_mm,forks,state) VALUES "
        "('PHOTO-E1','STAMP-N7','SITE-N12','GRID-C7','CAB-E1',"
        "'e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1e1',"
        "13,.84,6.3,1,'review') ON CONFLICT DO NOTHING"
    )
    if conn.execute("SELECT 1 FROM edge_assessments WHERE code='PHOTO-E1'").fetchone() is None:
        initial_ranges = {
            "strokes": {"lower": 12, "upper": 16, "integral": True},
            "roundness": {"lower": 0.80, "upper": 0.88, "integral": False},
            "spacing_mm": {"lower": 6.0, "upper": 6.6, "integral": False},
            "forks": {"lower": 1, "upper": 2, "integral": True},
        }
        thresholds = {
            "strokes": {"lower": 12, "upper": 14},
            "roundness": {"lower": 0.806, "upper": 0.874},
            "spacing_mm": {"lower": 5.97, "upper": 6.63},
            "forks": {"lower": 0, "upper": 3},
        }
        rationale = {
            "state": "remeasuring",
            "reason": ("Remeasure strokes: 0.600 of its initial range can pass at a cost of "
                       "10 minutes, the best pass-share to effort trade-off"),
            "candidate": {
                "feature": "strokes", "pass_ratio": 0.6, "remeasure_minutes": 10.0,
                "passing_window": {"lower": 12, "upper": 14},
            },
            "candidates_ranked": [{
                "feature": "strokes", "pass_ratio": 0.6, "remeasure_minutes": 10.0,
                "passing_window": {"lower": 12, "upper": 14},
            }],
        }
        job = conn.execute(
            "INSERT INTO jobs(kind,payload) VALUES ('remeasure_edge_feature',%s) RETURNING id",
            (Jsonb({"code": "PHOTO-E1", "feature": "strokes"}),),
        ).fetchone()
        conn.execute(
            "INSERT INTO edge_assessments(code,original,site,state,initial_ranges,thresholds,"
            "remeasure_feature,remeasure_job,rationale) VALUES "
            "('PHOTO-E1','STAMP-N7','SITE-N12','remeasuring',%s,%s,'strokes',%s,%s)",
            (Jsonb(initial_ranges), Jsonb(thresholds), job["id"], Jsonb(rationale)),
        )
        conn.execute(
            "INSERT INTO edge_judgement_log(assessment,stage,verdict) "
            "SELECT 'PHOTO-E1','initial', rationale FROM edge_assessments WHERE code='PHOTO-E1'"
        )
        conn.execute(
            "INSERT INTO edge_judgement_log(assessment,stage,verdict) VALUES "
            "('PHOTO-E1','dispatch',%s)",
            (Jsonb({"feature": "strokes", "retry": False}),),
        )
        for feature, minutes in (
            ("strokes", 10), ("roundness", 5), ("spacing_mm", 20), ("forks", 8),
        ):
            conn.execute(
                "INSERT INTO edge_remeasure_estimates(assessment,feature,minutes) "
                "VALUES ('PHOTO-E1',%s,%s) ON CONFLICT DO NOTHING",
                (feature, minutes),
            )
