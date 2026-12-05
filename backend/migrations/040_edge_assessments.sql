CREATE TABLE edge_assessments (
    code text PRIMARY KEY REFERENCES rubbing_dossiers(code),
    original text NOT NULL REFERENCES source_imprints(code),
    site text NOT NULL,
    state text NOT NULL CHECK(state IN ('remeasuring','eligible','manual')),
    initial_ranges jsonb NOT NULL,
    thresholds jsonb NOT NULL,
    remeasure_feature text CHECK(remeasure_feature IS NULL OR remeasure_feature IN
        ('strokes','roundness','spacing_mm','forks')),
    remeasure_job bigint REFERENCES jobs(id),
    remeasure_value double precision,
    rationale jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE edge_remeasure_estimates (
    assessment text NOT NULL REFERENCES edge_assessments(code) ON DELETE CASCADE,
    feature text NOT NULL CHECK(feature IN ('strokes','roundness','spacing_mm','forks')),
    minutes numeric(8,2) NOT NULL CHECK(minutes>0),
    PRIMARY KEY(assessment,feature)
);
CREATE TABLE edge_judgement_log (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    assessment text NOT NULL REFERENCES edge_assessments(code) ON DELETE CASCADE,
    stage text NOT NULL CHECK(stage IN ('initial','dispatch','remeasure','stale')),
    verdict jsonb NOT NULL,
    happened_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX edge_judgement_log_assessment ON edge_judgement_log(assessment,id);
