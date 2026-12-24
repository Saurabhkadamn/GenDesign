"""One copy of the database every day, kept for a week in private storage. Uploaded and exported files are not in it."""
import gzip
import json
from datetime import datetime, timezone

from . import db

FOLDER, KEEP, PAGE = "backups", 7, 500


async def people() -> list[dict]:
    """The sign-in service keeps its own list. Passwords are never copied: after a restore, people choose a new one."""
    found, page = [], 1
    while True:
        rows = (await db.auth(f"admin/users?page={page}&per_page=1000", admin=True))["users"]
        found += [{key: row.get(key) for key in ("id", "email", "email_confirmed_at", "created_at")} for row in rows]
        if len(rows) < 1000:
            return found
        page += 1


async def make() -> dict:
    tables = {}
    for table in await db.rpc("backup_tables", {}):
        rows = tables[table] = []
        while True:
            part = await db.rpc("backup_rows", {"p_table": table, "p_from": len(rows), "p_most": PAGE})
            rows += part
            if len(part) < PAGE:
                break
    now = datetime.now(timezone.utc)
    data = gzip.compress(json.dumps({"made": now.isoformat(), "people": await people(), "tables": tables}, ensure_ascii=False).encode())
    await db.storage(f"object/cad-private/{FOLDER}/{now:%Y-%m-%d}.json.gz", "POST", content=data, content_type="application/gzip")
    old = (await names())[KEEP:]
    if old:
        await db.storage("object/cad-private", "DELETE", body={"prefixes": [f"{FOLDER}/{name}" for name in old]})
    return {"rows": sum(map(len, tables.values())), "bytes": len(data)}


async def names() -> list[str]:
    """The newest first."""
    rows = await db.storage("object/list/cad-private", "POST", body={"prefix": FOLDER, "limit": 1000, "offset": 0})
    return sorted((row["name"] for row in rows if row["name"].endswith(".json.gz")), reverse=True)
