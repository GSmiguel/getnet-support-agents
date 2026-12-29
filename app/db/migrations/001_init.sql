CREATE EXTENSION IF NOT EXISTS vector;

-- Knowledge base -------------------------------------------------------------
CREATE TABLE documents (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    url         TEXT UNIQUE NOT NULL,
    title       TEXT NOT NULL,
    locale      TEXT NOT NULL,
    doc_type    TEXT NOT NULL,
    fetched_at  DATE NOT NULL
);

-- A chunk is what the LLM reads: one coherent section of a page.
CREATE TABLE chunks (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id  BIGINT NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    ordinal      INT NOT NULL,
    heading      TEXT NOT NULL,
    content      TEXT NOT NULL,
    error_codes  TEXT[] NOT NULL DEFAULT '{}',
    tsv          TSVECTOR NOT NULL,
    UNIQUE (document_id, ordinal)
);
CREATE INDEX chunks_tsv_idx ON chunks USING GIN (tsv);
CREATE INDEX chunks_error_codes_idx ON chunks USING GIN (error_codes);

-- The embedding model reads at most 128 tokens, so each chunk has several short
-- windows pointing back to it. Exact scan: the corpus is small enough that an
-- approximate index would only cost recall.
CREATE TABLE chunk_windows (
    chunk_id   BIGINT NOT NULL REFERENCES chunks (id) ON DELETE CASCADE,
    embedding  VECTOR(384) NOT NULL
);
CREATE INDEX chunk_windows_chunk_idx ON chunk_windows (chunk_id);

CREATE TABLE index_state (
    singleton    BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
    fingerprint  TEXT NOT NULL,
    indexed_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Customers (fictional demo data) ----------------------------------------------
CREATE TABLE customers (
    user_id             TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    business_name       TEXT NOT NULL,
    status              TEXT NOT NULL CHECK (status IN ('active', 'under_review', 'blocked')),
    settlement_plan     TEXT NOT NULL
        CHECK (settlement_plan IN ('same_day', 'two_business_days', 'thirty_days', 'standard')),
    settlement_bank     TEXT,
    settlement_account  TEXT
);

CREATE TABLE terminals (
    id                TEXT PRIMARY KEY,
    user_id           TEXT NOT NULL REFERENCES customers (user_id) ON DELETE CASCADE,
    model             TEXT NOT NULL,
    online            BOOLEAN NOT NULL,
    connection        TEXT NOT NULL,
    signal            TEXT NOT NULL,
    battery_pct       INT NOT NULL,
    last_error_code   TEXT,
    last_seen_minutes INT NOT NULL
);

-- Sales are stored relative to "today" so "yesterday's sales" always exist in the demo.
CREATE TABLE demo_transactions (
    id            TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL REFERENCES customers (user_id) ON DELETE CASCADE,
    days_ago      INT NOT NULL,
    at_time       TIME NOT NULL,
    amount_cents  BIGINT NOT NULL,
    fee_cents     BIGINT NOT NULL,
    method        TEXT NOT NULL CHECK (method IN ('debit', 'credit', 'pix', 'voucher')),
    installments  INT NOT NULL DEFAULT 1,
    status        TEXT NOT NULL CHECK (status IN ('approved', 'declined')),
    error_code    TEXT,
    decline_reason TEXT
);
CREATE INDEX demo_transactions_user_idx ON demo_transactions (user_id, days_ago);

-- Human handoff queue ------------------------------------------------------------
CREATE TABLE handoffs (
    protocol    TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL,
    category    TEXT NOT NULL,
    priority    TEXT NOT NULL,
    summary     TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open',
    trace_id    TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX handoffs_open_idx ON handoffs (user_id, category) WHERE status = 'open';
