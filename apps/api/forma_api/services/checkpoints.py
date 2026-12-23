"""LangGraph checkpoint connections.

Production uses Supabase's PostgreSQL session pooler. Tests and local API
work may use the in-memory saver when no database URL is configured.
"""
import os
from contextlib import asynccontextmanager
from collections.abc import Iterable

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool


class CheckpointConfigurationError(RuntimeError):
    pass


class _SequentialCursor:
    """Avoid Psycopg's implicit pipeline in executemany for checkpoint writes."""

    def __init__(self, cursor):
        self._cursor = cursor

    def __getattr__(self, name):
        return getattr(self._cursor, name)

    async def executemany(self, query, params_seq: Iterable):
        for params in params_seq:
            await self._cursor.execute(query, params)


class FormaPostgresSaver(AsyncPostgresSaver):
    """Official LangGraph saver with transactional, non-pipelined batch writes."""

    @asynccontextmanager
    async def _cursor(self, *, pipeline: bool = False):
        # The upstream saver requests pipeline=True for checkpoint blobs and
        # writes. Psycopg also pipelines executemany implicitly. Both paths
        # have produced SSL failures against this project's hosted database.
        # Keep upstream serialization and SQL while executing its batch inside
        # one ordinary transaction, one query at a time.
        async with super()._cursor(pipeline=False) as cursor:
            if pipeline:
                async with cursor.connection.transaction():
                    from .runs import lease_context
                    lease = lease_context.get()
                    if lease:
                        # Lock/validate the lease in the very same transaction as
                        # checkpoint writes; a check over HTTP would leave a race.
                        await cursor.execute('select public.check_research_fence(%s,%s,%s)',
                            (lease['run_id'],lease['worker'],lease['generation']))
                    yield _SequentialCursor(cursor)
            else:
                yield cursor


def checkpoint_database_url(database_url: str) -> str:
    """Use a session pooler for LangGraph's pipelined checkpoint writes."""
    options = conninfo_to_dict(database_url)
    host = str(options.get("host", ""))
    port = str(options.get("port", "5432"))
    if host.endswith(".pooler.supabase.com") and port == "6543":
        options["port"] = "5432"
    elif host.startswith("db.") and host.endswith(".supabase.co") and port == "6543":
        raise CheckpointConfigurationError(
            "LangGraph checkpoints require the Supabase session pooler or direct connection; "
            "the dedicated transaction pooler does not support query pipelining."
        )
    # A database inside a private network may run without TLS, but only when the
    # operator says so. Hosted databases always need an encrypted connection.
    plain = os.getenv("FORMA_DATABASE_TLS", "require") == "disable" and os.getenv("VERCEL") != "1"
    options["sslmode"] = "disable" if plain else "require"
    return make_conninfo(**options)


@asynccontextmanager
async def checkpoint_saver():
    database_url = os.getenv("SUPABASE_DATABASE_URL", "").strip()
    if not database_url:
        if os.getenv("VERCEL") == "1":
            raise CheckpointConfigurationError(
                "SUPABASE_DATABASE_URL is required for hosted LangGraph checkpoints."
            )
        yield InMemorySaver()
        return
    # A graph transition can spend minutes inside model and CAD calls between
    # checkpoints. Lease a checked connection for each saver operation instead
    # of pinning one socket for the entire graph invocation. LangGraph uses
    # query pipelines, so the transaction pooler is not compatible here.
    async with AsyncConnectionPool(
        checkpoint_database_url(database_url),
        kwargs={"autocommit": True, "prepare_threshold": None, "row_factory": dict_row},
        min_size=0,
        max_size=1,
        check=AsyncConnectionPool.check_connection,
    ) as pool:
        yield FormaPostgresSaver(pool)


async def setup_checkpoints() -> None:
    database_url = os.getenv("SUPABASE_DATABASE_URL", "").strip()
    if not database_url:
        raise CheckpointConfigurationError("SUPABASE_DATABASE_URL is not configured.")
    async with checkpoint_saver() as saver:
        await saver.setup()


async def setup_and_harden() -> None:
    """Create official saver tables, then deny browser roles access."""
    await setup_checkpoints()
    database_url = checkpoint_database_url(os.environ["SUPABASE_DATABASE_URL"])
    connection = await AsyncConnection.connect(database_url, autocommit=True,
        prepare_threshold=None)
    try:
        async with connection.cursor() as cursor:
            for table in ("checkpoint_migrations", "checkpoints", "checkpoint_blobs", "checkpoint_writes"):
                await cursor.execute(f'ALTER TABLE IF EXISTS public."{table}" ENABLE ROW LEVEL SECURITY')
                await cursor.execute(f'REVOKE ALL ON public."{table}" FROM PUBLIC, anon, authenticated')
    finally:
        await connection.close()
