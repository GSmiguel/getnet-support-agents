CREATE TABLE conversations (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id          TEXT NOT NULL,
    language         TEXT NOT NULL DEFAULT 'pt',
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_message_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX conversations_last_message_idx ON conversations (last_message_at);

-- Text is masked before it is stored.
CREATE TABLE messages (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    conversation_id  UUID NOT NULL REFERENCES conversations (id) ON DELETE CASCADE,
    author           TEXT NOT NULL CHECK (author IN ('customer', 'assistant', 'operator')),
    operator         TEXT,
    text             TEXT NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX messages_conversation_idx ON messages (conversation_id, id);

-- open: waiting, the assistant still answers. in_progress: a human has the conversation.
ALTER TABLE handoffs
    ADD COLUMN conversation_id  UUID REFERENCES conversations (id) ON DELETE SET NULL,
    ADD COLUMN operator         TEXT,
    ADD COLUMN resolution       TEXT,
    ADD COLUMN closed_at        TIMESTAMPTZ,
    ADD CONSTRAINT handoffs_status_check CHECK (status IN ('open', 'in_progress', 'closed'));
DROP INDEX handoffs_open_idx;
CREATE INDEX handoffs_active_idx ON handoffs (user_id, category) WHERE status <> 'closed';
CREATE INDEX handoffs_conversation_idx ON handoffs (conversation_id) WHERE status <> 'closed';
