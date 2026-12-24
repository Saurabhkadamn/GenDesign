"""Turn a daily backup into SQL that fills a new, empty database.

  python scripts/restore_backup.py backup-2026-12-24.json.gz restore.sql
  psql "$SUPABASE_DATABASE_URL" -v ON_ERROR_STOP=1 -f restore.sql

First apply every migration to the new project. The SQL stops when the database already has projects.
Passwords are not in a backup: people use "Forgot password" once. Uploaded and exported files are not in it either.
"""
import gzip
import json
import sys

START = """begin;
do $$ begin if exists(select 1 from public.projects) then raise exception 'This database already has projects. Nothing was changed.'; end if; end $$;
set local session_replication_role=replica;
create function pg_temp.fill(place text, rows jsonb) returns void language plpgsql as $$
declare names text;
begin
  select string_agg(quote_ident(attname), ',') into names from pg_attribute
    where attrelid=place::regclass and attnum>0 and not attisdropped and attgenerated='' and rows->0 ? attname;
  execute format('insert into %s(%s) overriding system value select %s from jsonb_populate_recordset(null::%s, $1)', place, names, names, place) using rows;
end $$;
"""
END = """do $$ declare c record; begin
  for c in select a.attrelid::regclass::text place, a.attname name from pg_attribute a join pg_class t on t.oid=a.attrelid
    where t.relnamespace='public'::regnamespace and t.relkind='r' and a.attidentity<>'' and not a.attisdropped loop
    execute format('select setval(pg_get_serial_sequence(%L,%L), coalesce(max(%I),0)+1, false) from %s', c.place, c.name, c.name, c.place);
  end loop;
end $$;
commit;
"""
# What the sign-in service expects in a row that it did not write itself.
PERSON = {"instance_id": "00000000-0000-0000-0000-000000000000", "aud": "authenticated", "role": "authenticated", "encrypted_password": "",
          "confirmation_token": "", "recovery_token": "", "email_change": "", "email_change_token_new": "",
          "raw_app_meta_data": {"provider": "email", "providers": ["email"]}, "raw_user_meta_data": {}}


def fill(table, rows, size=200):
    for start in range(0, len(rows), size):
        text = json.dumps(rows[start:start + size], ensure_ascii=False)
        mark = "$rows$"
        while mark in text:
            mark = mark[:-1] + "x$"
        yield f"select pg_temp.fill('{table}', {mark}{text}{mark}::jsonb);\n"


def sql(data):
    yield START
    yield "truncate " + ",".join(f"public.{name}" for name in data["tables"]) + " cascade;\n"
    yield from fill("auth.users", [{**PERSON, "updated_at": person["created_at"], **person} for person in data["people"]])
    for name, rows in data["tables"].items():
        yield from fill(f"public.{name}", rows)
    yield END


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    with gzip.open(sys.argv[1], "rt", encoding="utf-8") as source, open(sys.argv[2], "w", encoding="utf-8", newline="\n") as target:
        target.writelines(sql(json.load(source)))
