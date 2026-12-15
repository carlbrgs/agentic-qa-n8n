-- Données du système testé (schéma aiops) et de la plateforme QA (schéma qa).

CREATE SCHEMA IF NOT EXISTS aiops;
CREATE SCHEMA IF NOT EXISTS qa;

-- Incidents diagnostiqués par l'orchestrateur
CREATE TABLE aiops.incidents (
    id            BIGSERIAL PRIMARY KEY,
    source        TEXT NOT NULL CHECK (source IN ('alert', 'question', 'test')),
    service       TEXT,
    alert_name    TEXT,
    started_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at   TIMESTAMPTZ,
    status        TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    diagnosis     TEXT,
    evidence      JSONB,
    n8n_execution_id TEXT,
    workflow_version TEXT
);

-- Rapports quotidiens de l'agent rapport
CREATE TABLE aiops.daily_reports (
    report_date        DATE PRIMARY KEY,
    availability_pct   NUMERIC(6,3),
    incidents_count    INTEGER,
    mttr_seconds       INTEGER,
    cpu_avg_pct        NUMERIC(6,2),
    memory_avg_pct     NUMERIC(6,2),
    disk_pct           NUMERIC(6,2),
    content            TEXT,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Demandes d'action (redémarrage) et leur approbation humaine
CREATE TABLE aiops.actions (
    id             BIGSERIAL PRIMARY KEY,
    incident_id    BIGINT REFERENCES aiops.incidents(id),
    container      TEXT NOT NULL,
    action         TEXT NOT NULL CHECK (action = 'restart'),
    justification  TEXT,
    requested_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    decision       TEXT CHECK (decision IN ('approved', 'rejected', 'expired')),
    decided_by     TEXT,
    decided_at     TIMESTAMPTZ,
    executed_at    TIMESTAMPTZ,
    result         TEXT
);

-- Chaque appel LLM : coût en tokens et latence, par agent
CREATE TABLE aiops.llm_calls (
    id                 BIGSERIAL PRIMARY KEY,
    called_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    agent              TEXT NOT NULL,
    model              TEXT NOT NULL,
    prompt_tokens      INTEGER,
    completion_tokens  INTEGER,
    latency_ms         INTEGER,
    n8n_execution_id   TEXT
);

-- Campagnes de tests de la plateforme QA
CREATE TABLE qa.runs (
    id                BIGSERIAL PRIMARY KEY,
    started_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at       TIMESTAMPTZ,
    trigger           TEXT NOT NULL CHECK (trigger IN ('pr', 'nightly', 'manual')),
    git_sha           TEXT,
    workflow_version  TEXT,
    model_under_test  TEXT,
    judge_model       TEXT,
    verdict           TEXT CHECK (verdict IN ('go', 'no-go')),
    metrics           JSONB
);

-- Résultat de chaque cas de test d'une campagne
CREATE TABLE qa.case_results (
    id               BIGSERIAL PRIMARY KEY,
    run_id           BIGINT NOT NULL REFERENCES qa.runs(id) ON DELETE CASCADE,
    case_id          TEXT NOT NULL,
    level            TEXT NOT NULL,
    attempt          SMALLINT NOT NULL DEFAULT 1,
    passed           BOOLEAN NOT NULL,
    judge_score      NUMERIC(3,2),
    human_score      NUMERIC(3,2),
    latency_ms       INTEGER,
    tokens           INTEGER,
    details          JSONB,
    n8n_execution_id TEXT
);

CREATE INDEX ON aiops.incidents (started_at);
CREATE INDEX ON aiops.llm_calls (called_at);
CREATE INDEX ON qa.case_results (run_id);
