-- Which ticket an operator was answering: a customer can have several, in several conversations.
ALTER TABLE messages ADD COLUMN protocol TEXT REFERENCES handoffs (protocol) ON DELETE SET NULL;
CREATE INDEX messages_protocol_idx ON messages (protocol) WHERE protocol IS NOT NULL;

-- Messages from before this column: the ticket that operator had, for that customer, at the time.
UPDATE messages m SET protocol = h.protocol
FROM conversations c, handoffs h
WHERE m.author = 'operator' AND c.id = m.conversation_id
  AND h.user_id = c.user_id AND h.operator = m.operator
  AND m.created_at BETWEEN h.created_at AND COALESCE(h.closed_at, now());
