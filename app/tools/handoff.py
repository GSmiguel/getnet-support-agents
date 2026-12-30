import secrets
from typing import Literal, get_args

from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field

Category = Literal["fraud", "account", "payments", "terminal", "other"]
Priority = Literal["normal", "high", "urgent"]
PRIORITIES = get_args(Priority)  # lowest to highest


class HandoffArgs(BaseModel):
    category: Category
    priority: Priority = Field(description="urgent only for fraud, theft or total sales stoppage.")
    summary: str = Field(
        description="What a human needs to continue, in Portuguese, 2-4 sentences."
    )


class Handoff(BaseModel):
    protocol: str
    category: Category
    priority: Priority


class HandoffQueue:
    """Queue read by human operators. Here a table; in production, the CRM or a Teams channel."""

    def __init__(self, pool: AsyncConnectionPool):
        self._pool = pool

    async def create(self, user_id: str, args: HandoffArgs, trace_id: str) -> Handoff:
        """Open a ticket, or add to the one opened for the same subject in the last hour."""
        async with self._pool.connection() as conn:
            # Serialises concurrent requests from the same user so duplicates cannot race.
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (user_id,))
            cursor = await conn.execute(
                "SELECT protocol, category, priority FROM handoffs WHERE user_id = %s"
                " AND category = %s AND status = 'open' AND created_at > now() - interval '1 hour'"
                " ORDER BY created_at DESC LIMIT 1",
                (user_id, args.category),
            )
            if row := await cursor.fetchone():
                # Same protocol for the customer, but the operator must see what is new.
                priority = max(row["priority"], args.priority, key=PRIORITIES.index)
                await conn.execute(
                    "UPDATE handoffs SET priority = %s, summary = summary || %s"
                    " WHERE protocol = %s",
                    (
                        priority,
                        f"\n\nNovo contato (trace {trace_id}): {args.summary}",
                        row["protocol"],
                    ),
                )
                return Handoff(**row | {"priority": priority})
            protocol = f"GN-{secrets.randbelow(10**8):08d}"
            await conn.execute(
                "INSERT INTO handoffs (protocol, user_id, category, priority, summary, trace_id)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                (protocol, user_id, args.category, args.priority, args.summary, trace_id),
            )
        return Handoff(protocol=protocol, category=args.category, priority=args.priority)
