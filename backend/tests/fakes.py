"""In-memory connection used by tests because no PostgreSQL server is available here."""
import re

from psycopg.types.json import Jsonb


def plain(value):
    if isinstance(value, Jsonb):
        return plain(value.obj)
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value


class FakeStore:
    def __init__(self):
        self.tables = {
            name: {} for name in (
                "jobs", "edge_assessments", "edge_remeasure_estimates",
                "edge_judgement_log", "source_imprints", "known_mark_descriptors",
                "rubbing_dossiers",
            )
        }
        self._job = 0
        self._log = 0

    def next_job(self):
        self._job += 1
        return self._job

    def next_log(self):
        self._log += 1
        return self._log


class FakeCursor:
    def __init__(self, store):
        self.store = store
        self._rows = []

    def execute(self, sql, params=None):
        self._rows = []
        s = " ".join(sql.split())
        p = params if isinstance(params, (tuple, list)) else tuple()
        store = self.store

        m = re.match(r"SELECT \* FROM (\w+) WHERE code=%s FOR (?:UPDATE|SHARE)$", s)
        if m:
            self._rows = [dict(r) for r in store.tables[m.group(1)].values() if r["code"] == p[0]]
            return self
        m = re.match(r"SELECT 1 FROM (\w+) WHERE code=%s$", s)
        if m:
            self._rows = [{"one": 1}] if p[0] in store.tables[m.group(1)] else []
            return self
        if s.startswith("SELECT * FROM source_imprints WHERE code=%s"):
            self._rows = [dict(store.tables["source_imprints"][p[0]])]
            return self
        if s.startswith("SELECT ref,mark_group,strokes,roundness,spacing_mm,forks FROM known_mark_descriptors"):
            rows = [dict(r) for r in store.tables["known_mark_descriptors"].values() if r["site"] == p[0]]
            self._rows = sorted(rows, key=lambda r: r["ref"])[:180]
            return self
        if s.startswith("INSERT INTO jobs"):
            job_id = store.next_job()
            store.tables["jobs"][job_id] = {
                "id": job_id, "kind": p[0], "payload": p[1], "status": "queued",
                "result": None, "error": None, "created_at": None, "completed_at": None,
            }
            self._rows = [{"id": job_id, "kind": p[0], "status": "queued"}]
            return self
        if s.startswith("SELECT id,status FROM jobs WHERE id=%s"):
            job = store.tables["jobs"].get(p[0])
            self._rows = [dict(job)] if job else []
            return self
        if s.startswith("SELECT id,kind,status,error FROM jobs WHERE id=%s"):
            job = store.tables["jobs"].get(p[0])
            self._rows = [dict(job)] if job else []
            return self
        if re.match(r"SELECT id, kind, status, result, error, created_at, completed_at FROM jobs", s):
            job = store.tables["jobs"].get(p[0])
            self._rows = [dict(job)] if job else []
            return self
        if s.startswith("INSERT INTO edge_assessments"):
            row = {
                "code": p[0], "original": p[1], "site": p[2], "state": p[3],
                "initial_ranges": p[4], "thresholds": p[5],
                "remeasure_feature": p[6], "remeasure_job": p[7],
                "remeasure_value": None, "rationale": p[8],
            }
            store.tables["edge_assessments"][p[0]] = row
            self._rows = [dict(row)]
            return self
        if s.startswith("UPDATE edge_assessments SET state=%s, remeasure_value=%s"):
            row = store.tables["edge_assessments"][p[3]]
            row["state"], row["remeasure_value"], row["rationale"] = p[0], p[1], p[2]
            self._rows = [dict(row)]
            return self
        if s.startswith("UPDATE edge_assessments SET remeasure_job=%s"):
            row = store.tables["edge_assessments"][p[1]]
            row["remeasure_job"] = p[0]
            self._rows = [dict(row)]
            return self
        if s.startswith("INSERT INTO edge_remeasure_estimates"):
            store.tables["edge_remeasure_estimates"][(p[0], p[1])] = {
                "assessment": p[0], "feature": p[1], "minutes": p[2],
            }
            return self
        if s.startswith("SELECT feature,minutes FROM edge_remeasure_estimates"):
            self._rows = [
                dict(r) for r in store.tables["edge_remeasure_estimates"].values()
                if r["assessment"] == p[0]
            ]
            return self
        if s.startswith("INSERT INTO edge_judgement_log"):
            log_id = store.next_log()
            store.tables["edge_judgement_log"][log_id] = {
                "id": log_id, "assessment": p[0], "stage": p[1], "verdict": p[2],
            }
            return self
        if s.startswith("SELECT stage,verdict,happened_at FROM edge_judgement_log"):
            self._rows = [
                {"stage": r["stage"], "verdict": r["verdict"], "happened_at": f"t{r['id']}"}
                for r in store.tables["edge_judgement_log"].values()
                if r["assessment"] == p[0]
            ]
            return self
        if s.startswith("SELECT * FROM rubbing_dossiers WHERE code=%s"):
            dossier = store.tables["rubbing_dossiers"].get(p[0])
            self._rows = [dict(dossier)] if dossier else []
            return self
        raise AssertionError(f"Unsupported SQL in fake connection: {s}")

    def fetchone(self):
        return plain(self._rows[0]) if self._rows else None

    def fetchall(self):
        return [plain(r) for r in self._rows]


class FakeConn:
    def __init__(self, store):
        self.store = store

    def execute(self, sql, params=None):
        return FakeCursor(self.store).execute(sql, params)

    def transaction(self):
        class _Ctx:
            def __enter__(self_inner):
                return None

            def __exit__(self_inner, *exc):
                return False
        return _Ctx()


def seed_store(store):
    ring_rows = [
        (12, 0.80, 6.0, 1), (13, 0.84, 6.3, 1), (14, 0.88, 6.6, 2),
        (13, 0.82, 6.2, 2), (12, 0.86, 6.4, 1),
    ]
    groups = {
        "ring": ring_rows,
        "wedge": [(7, 0.26, 3.0, 4)] * 5,
        "meander": [(22, 0.49, 10.0, 6)] * 5,
    }
    for group, rows in groups.items():
        for i, (strokes, roundness, spacing, forks) in enumerate(rows):
            ref = f"REG-{group.upper()}-{i+1}"
            store.tables["known_mark_descriptors"][ref] = {
                "ref": ref, "site": "SITE-N12", "mark_group": group,
                "strokes": strokes, "roundness": roundness,
                "spacing_mm": spacing, "forks": forks,
            }
    store.tables["source_imprints"]["STAMP-N7"] = {
        "code": "STAMP-N7", "site": "SITE-N12", "findspot": "GRID-C7",
        "source_seal": "SEAL-N7", "mark_group": "ring",
    }
    store.tables["rubbing_dossiers"]["PHOTO-E1"] = {
        "code": "PHOTO-E1", "original": "STAMP-N7", "site": "SITE-N12",
        "findspot": "GRID-C7", "state": "review",
    }


def payload(**ranges):
    bands = {
        "strokes": {"lower": 12, "upper": 14},
        "roundness": {"lower": 0.80, "upper": 0.88},
        "spacing_mm": {"lower": 6.0, "upper": 6.6},
        "forks": {"lower": 1, "upper": 2},
    }
    bands.update(ranges)
    return {
        "code": "PHOTO-E1",
        "ranges": bands,
        "remeasure_minutes": {
            "strokes": 10, "roundness": 5, "spacing_mm": 20, "forks": 8,
        },
    }
