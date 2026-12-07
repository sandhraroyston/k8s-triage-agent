"""Postgres connection pool and the LangGraph checkpointer.

The checkpointer saves the graph state after every node, keyed by thread_id, so a run
paused at approval survives a restart of the API process.

Connection settings, all three needed:
- autocommit=True: setup() runs migrations (including CREATE INDEX CONCURRENTLY, which
  cannot run inside a transaction) and every checkpoint write must be committed at once.
- row_factory=dict_row: PostgresSaver reads result rows by column name.
- prepare_threshold=0: the setting LangGraph's docs use with a pool; the checkpointer
  repeats the same few queries, so they are prepared on first use.

Check it by hand (Postgres port-forward running):  uv run python -m agent.store
"""
from __future__ import annotations

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from agent.config import DATABASE_URL

POOL_MAX_SIZE = 5  # Postgres has a 256Mi limit; a few connections are plenty


def open_pool(url: str | None = None) -> ConnectionPool:
    """Open the pool and wait until it has a working connection, so a missing
    port-forward or a wrong password fails here, at startup, with a clear error."""
    url = url or DATABASE_URL
    if not url:
        raise RuntimeError("DATABASE_URL is not set; see .env.example")
    pool = ConnectionPool(
        url,
        min_size=1,
        max_size=POOL_MAX_SIZE,
        open=False,
        kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0},
    )
    pool.open(wait=True, timeout=10)
    return pool


def make_checkpointer(pool: ConnectionPool) -> PostgresSaver:
    """PostgresSaver on the pool. setup() creates or migrates LangGraph's tables;
    it is safe to call on every startup."""
    saver = PostgresSaver(pool)
    saver.setup()
    return saver


def threads_for_fingerprint(pool: ConnectionPool, fingerprint: str) -> list[str]:
    """Thread ids of every stored run for one alert fingerprint (thread_id is
    '<fingerprint>-<startsAt>', see agent.graph.thread_id_for).

    Relies on LangGraph's PostgresSaver table layout: a `checkpoints` table with a
    `thread_id` column. Re-check this query if langgraph-checkpoint-postgres changes it.
    Alertmanager fingerprints are hex, so they contain no LIKE wildcards (% or _) and
    need no escaping. The table is small, so a prefix scan is fine without an index."""
    with pool.connection() as conn:
        rows = conn.execute(
            "SELECT DISTINCT thread_id FROM checkpoints WHERE thread_id LIKE %s",
            (f"{fingerprint}-%",),
        ).fetchall()
    return sorted(r["thread_id"] for r in rows)


def _check() -> None:
    pool = open_pool()
    try:
        make_checkpointer(pool)
        with pool.connection() as conn:
            tables = [r["table_name"] for r in conn.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name LIKE 'checkpoint%' "
                "ORDER BY table_name").fetchall()]
            migrations = conn.execute(
                "SELECT count(*) AS n FROM checkpoint_migrations").fetchone()["n"]
            threads = conn.execute(
                "SELECT count(DISTINCT thread_id) AS n FROM checkpoints").fetchone()["n"]
        print(f"tables: {', '.join(tables)}")
        print(f"migrations applied: {migrations}")
        print(f"threads stored: {threads}")
    finally:
        pool.close()


if __name__ == "__main__":
    _check()
