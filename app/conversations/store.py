from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from psycopg_pool import AsyncConnectionPool

from app.agents.contracts import Author, Message
from app.errors import ConversationExpired, ConversationNotFound

# A customer waiting for a human must not lose the conversation, however long it takes.
_WAITING = (
    "EXISTS (SELECT 1 FROM handoffs h WHERE h.conversation_id = c.id AND h.status <> 'closed')"
)


@dataclass(frozen=True)
class Conversation:
    id: UUID
    user_id: str
    language: str


@dataclass(frozen=True)
class StoredMessage(Message):
    id: int
    created_at: datetime


class Conversations:
    """What was said, by whom. Always read together with the owner's `user_id`."""

    def __init__(self, pool: AsyncConnectionPool, ttl_hours: int, retention_days: int):
        self._pool = pool
        self._ttl_hours = ttl_hours
        self._retention_days = retention_days

    async def start(self, user_id: str) -> Conversation:
        async with self._pool.connection() as conn:
            await conn.execute(
                "DELETE FROM conversations c WHERE last_message_at < now()"  # noqa: S608
                f" - make_interval(days => %s) AND NOT {_WAITING}",
                (self._retention_days,),
            )
            cursor = await conn.execute(
                "INSERT INTO conversations (user_id) VALUES (%s) RETURNING id, user_id, language",
                (user_id,),
            )
            return Conversation(**await cursor.fetchone())

    async def resume(self, user_id: str, conversation_id: UUID) -> Conversation:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT id, user_id, language, last_message_at < now()"  # noqa: S608
                f" - make_interval(hours => %s) AND NOT {_WAITING} AS expired"
                " FROM conversations c WHERE id = %s AND user_id = %s",
                (self._ttl_hours, conversation_id, user_id),
            )
            row = await cursor.fetchone()
        if not row:  # the same answer whether it belongs to someone else or never existed
            raise ConversationNotFound
        if row.pop("expired"):
            raise ConversationExpired
        return Conversation(**row)

    async def add(
        self,
        conversation_id: UUID,
        author: Author,
        text: str,
        operator: str | None = None,
        protocol: str | None = None,
    ) -> StoredMessage:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE conversations SET last_message_at = now() WHERE id = %s", (conversation_id,)
            )
            cursor = await conn.execute(
                "INSERT INTO messages (conversation_id, author, text, operator, protocol)"
                " VALUES (%s, %s, %s, %s, %s) RETURNING id, author, text, created_at",
                (conversation_id, author, text, operator, protocol),
            )
            return StoredMessage(**await cursor.fetchone())

    async def set_language(self, conversation_id: UUID, language: str) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE conversations SET language = %s WHERE id = %s", (language, conversation_id)
            )

    async def messages(
        self, conversation_id: UUID, after: int = 0, limit: int = 200
    ) -> list[StoredMessage]:
        """The latest ones, oldest first."""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT * FROM (SELECT id, author, text, created_at FROM messages"
                " WHERE conversation_id = %s AND id > %s ORDER BY id DESC LIMIT %s) AS latest"
                " ORDER BY id",
                (conversation_id, after, limit),
            )
            return [StoredMessage(**row) for row in await cursor.fetchall()]

    async def owned_messages(
        self, user_id: str, conversation_id: UUID, after: int
    ) -> list[StoredMessage]:
        """For the customer to read, even after the conversation has expired."""
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT 1 FROM conversations WHERE id = %s AND user_id = %s",
                (conversation_id, user_id),
            )
            if not await cursor.fetchone():
                raise ConversationNotFound
        return await self.messages(conversation_id, after)
