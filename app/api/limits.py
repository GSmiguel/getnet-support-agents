from psycopg_pool import AsyncConnectionPool


class RateLimiter:
    """Requests per customer in each minute, counted in Postgres so that replicas share it."""

    def __init__(self, pool: AsyncConnectionPool, per_minute: int):
        self._pool = pool
        self._per_minute = per_minute

    async def seconds_to_wait(self, subject: str) -> int:
        """Counts this request. 0 when it may go on."""
        async with self._pool.connection() as conn:
            # One row per customer, reused every minute, so the table needs no cleaning.
            cursor = await conn.execute(
                "INSERT INTO rate_limits AS r (subject, minute, requests)"
                " VALUES (%s, date_trunc('minute', now()), 1)"
                " ON CONFLICT (subject) DO UPDATE SET minute = EXCLUDED.minute, requests ="
                " CASE WHEN r.minute = EXCLUDED.minute THEN r.requests + 1 ELSE 1 END"
                " RETURNING requests, ceil(60 - extract(second FROM now()))::int AS wait",
                (subject,),
            )
            row = await cursor.fetchone()
        return max(1, row["wait"]) if row["requests"] > self._per_minute else 0
