import secrets
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field

from app.errors import TicketConflict, TicketNotFound

Category = Literal["fraud", "account", "payments", "terminal", "other"]
Priority = Literal["normal", "high", "urgent"]
PRIORITIES = get_args(Priority)  # lowest to highest


class HandoffArgs(BaseModel):
    category: Category
    priority: Priority = Field(description="urgent only for fraud, theft or total sales stoppage.")
    summary: str = Field(
        description="What a human needs to continue, in Portuguese, 2-4 sentences."
    )


class _Continues(BaseModel):
    continues: str | None = Field(
        description="Protocol of the ticket in <open_tickets> about the same matter, or null."
    )


# For a customer who already has tickets. This order of the bases puts `continues` first, because
# the model fills the fields in order and the summary depends on it.
class FollowUpArgs(HandoffArgs, _Continues):
    pass


class Handoff(BaseModel):
    protocol: str
    category: Category
    priority: Priority


class Ticket(Handoff):
    """What the operator sees."""

    status: Literal["open", "in_progress", "closed"]
    user_id: str
    summary: str
    conversation_id: UUID | None
    operator: str | None
    resolution: str | None
    trace_id: str | None
    created_at: datetime


_TICKET = (
    "SELECT protocol, category, priority, status, user_id, summary, conversation_id, operator,"
    " resolution, trace_id, created_at FROM handoffs"
)


class HandoffQueue:
    """Queue read by human operators. Here a table; in production, the CRM or a Teams channel."""

    def __init__(self, pool: AsyncConnectionPool):
        self._pool = pool

    async def create(
        self,
        user_id: str,
        args: HandoffArgs,
        trace_id: str,
        conversation_id: UUID | None = None,
        continues: str | None = None,
    ) -> Handoff:
        """Open a ticket or add to one that is not closed: the one it `continues`, or else, for the
        same category, the one a human has or that was opened in the last hour. The ticket follows
        the customer to the conversation they are in now."""
        async with self._pool.connection() as conn:
            # Serialises concurrent requests from the same user so duplicates cannot race.
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (user_id,))
            cursor = await conn.execute(
                "SELECT protocol, category, priority FROM handoffs WHERE user_id = %s"
                " AND status <> 'closed' AND (protocol = %s OR category = %s"
                " AND (status = 'in_progress' OR created_at > now() - interval '1 hour'))"
                " ORDER BY protocol IS NOT DISTINCT FROM %s DESC, created_at DESC LIMIT 1",
                (user_id, continues, args.category, continues),
            )
            if row := await cursor.fetchone():
                # Same protocol for the customer, but the operator must see what is new.
                priority = max(row["priority"], args.priority, key=PRIORITIES.index)
                await conn.execute(
                    "UPDATE handoffs SET priority = %s, summary = summary || %s,"
                    " conversation_id = COALESCE(%s, conversation_id)"
                    " WHERE protocol = %s",
                    (
                        priority,
                        f"\n\nNovo contato (trace {trace_id}): {args.summary}",
                        conversation_id,
                        row["protocol"],
                    ),
                )
                return Handoff(**row | {"priority": priority})
            protocol = f"GN-{secrets.randbelow(10**8):08d}"
            # Closed while this was being written, so the summary leaves out what that one says.
            before = f"Continua o chamado {continues}, já encerrado. " if continues else ""
            await conn.execute(
                "INSERT INTO handoffs (protocol, user_id, category, priority, summary, trace_id,"
                " conversation_id) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (
                    protocol,
                    user_id,
                    args.category,
                    args.priority,
                    before + args.summary,
                    trace_id,
                    conversation_id,
                ),
            )
        return Handoff(protocol=protocol, category=args.category, priority=args.priority)

    async def _one(self, query: str, *params) -> Ticket | None:
        async with self._pool.connection() as conn:
            row = await (await conn.execute(query, params)).fetchone()
        return Ticket(**row) if row else None

    async def get(self, protocol: str) -> Ticket | None:
        return await self._one(f"{_TICKET} WHERE protocol = %s", protocol)

    async def not_closed(self, user_id: str) -> list[Ticket]:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                f"{_TICKET} WHERE user_id = %s AND status <> 'closed'"
                " ORDER BY created_at DESC LIMIT 5",
                (user_id,),
            )
            return [Ticket(**row) for row in await cursor.fetchall()]

    async def held_by_human(self, conversation_id: UUID) -> Ticket | None:
        return await self._one(
            f"{_TICKET} WHERE conversation_id = %s AND status = 'in_progress' LIMIT 1",
            conversation_id,
        )

    async def list(self, status: str) -> list[Ticket]:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(
                f"{_TICKET} WHERE status = %s"
                " ORDER BY array_position(%s, priority) DESC, created_at LIMIT 100",
                (status, list(PRIORITIES)),
            )
            return [Ticket(**row) for row in await cursor.fetchall()]

    async def claim(self, protocol: str, operator: str) -> Ticket:
        """Take a ticket. Taking one's own again changes nothing."""
        async with self._pool.connection() as conn:
            # One statement, so two operators cannot both succeed.
            await conn.execute(
                "UPDATE handoffs SET status = 'in_progress', operator = %s"
                " WHERE protocol = %s AND status = 'open'",
                (operator, protocol),
            )
        if not (ticket := await self.get(protocol)):
            raise TicketNotFound
        if ticket.status == "closed":
            raise TicketConflict("the ticket is closed")
        if ticket.operator != operator:
            raise TicketConflict("another operator has this ticket")
        return ticket

    async def close(self, protocol: str, operator: str, resolution: str) -> Ticket:
        async with self._pool.connection() as conn:
            await conn.execute(
                "UPDATE handoffs SET status = 'closed', resolution = %s, closed_at = now()"
                " WHERE protocol = %s AND operator = %s AND status = 'in_progress'",
                (resolution, protocol, operator),
            )
        return await self.get(protocol)
