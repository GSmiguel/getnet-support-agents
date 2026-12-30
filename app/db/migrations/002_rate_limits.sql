CREATE TABLE rate_limits (
    subject   TEXT PRIMARY KEY,
    minute    TIMESTAMPTZ NOT NULL,
    requests  INT NOT NULL
);
