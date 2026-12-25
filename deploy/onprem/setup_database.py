"""Bring the database up to date. Safe to run again: finished steps are skipped."""
import asyncio
import os
from pathlib import Path

import psycopg

from forma_api.services.checkpoints import checkpoint_database_url, setup_and_harden


def migrate(folder):
    with psycopg.connect(checkpoint_database_url(os.environ["SUPABASE_DATABASE_URL"])) as connection:
        connection.execute("select pg_advisory_lock(727001)")
        connection.execute("create table if not exists public.forma_migrations(name text primary key, applied_at timestamptz default now())")
        connection.execute("alter table public.forma_migrations enable row level security")
        connection.execute("revoke all on public.forma_migrations from public, anon, authenticated")
        connection.commit()
        done = {row[0] for row in connection.execute("select name from public.forma_migrations")}
        if not done and connection.execute("select to_regclass('supabase_migrations.schema_migrations')").fetchone()[0]:
            # This database was made by the Supabase tools, which keep their own list. Take it over, or every step would run twice.
            made = {str(row[0]) for row in connection.execute("select version from supabase_migrations.schema_migrations")}
            done = {path.name for path in folder.glob("*.sql") if path.name.split("_")[0] in made}
            for name in sorted(done):
                connection.execute("insert into public.forma_migrations(name) values(%s)", (name,))
            connection.commit()
        if not done and connection.execute("select to_regclass('public.projects')").fetchone()[0]:
            raise SystemExit("This database already has designs but no list of finished steps. Nothing was changed.")
        for path in sorted(folder.glob("*.sql")):
            if path.name in done:
                continue
            with connection.transaction():  # one migration is applied completely or not at all
                connection.execute(path.read_text(encoding="utf-8"), prepare=False)
                connection.execute("insert into public.forma_migrations(name) values(%s)", (path.name,))
            print("applied", path.name, flush=True)


if __name__ == "__main__":
    if not os.getenv("SUPABASE_DATABASE_URL", "").strip():
        newest = max(path.name for path in Path(__file__).with_name("migrations").glob("*.sql"))
        raise SystemExit(print(f"No database address is set, so the tables stay as they are. This version needs all steps up to {newest}."))
    migrate(Path(__file__).with_name("migrations"))
    asyncio.run(setup_and_harden())
    print("The database is ready.")
