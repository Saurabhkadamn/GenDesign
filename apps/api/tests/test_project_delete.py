"""Deleting a project: records first, then every private file in its two folders."""
import pytest
from fastapi import HTTPException

from forma_api import db, execution
from forma_api.repositories import projects

OWNER, PROJECT = "o", "00000000-0000-4000-8000-000000000001"


class Store:
    """Folders and files, listed one level at a time as Supabase Storage does."""

    def __init__(self, monkeypatch, files, broken=""):
        self.files, self.broken, self.order = set(files), broken, []
        monkeypatch.setattr(db, "storage", self.storage)
        monkeypatch.setattr(db, "rpc", self.rpc)
        monkeypatch.setattr(execution, "executor", lambda: self)

    async def storage(self, path, method="GET", body=None):
        if method == "DELETE":
            self.order.append("files")
            self.files -= set(body["prefixes"])
            return []
        base = body["prefix"] + "/"
        if self.broken and base.startswith(self.broken):
            raise HTTPException(503, "down")
        below = {f[len(base):] for f in self.files if f.startswith(base)}
        rows = sorted({(name.split("/")[0], "/" not in name) for name in below})
        return [{"name": n, "id": n if is_file else None} for n, is_file in rows][body["offset"]:body["offset"] + body["limit"]]

    async def rpc(self, name, data):
        if name == "project_for":
            return [{"id": PROJECT, "owner_id": OWNER}]
        self.order.append(name)
        return "box"

    async def destroy(self, name):
        self.order.append("destroy " + name)
        raise RuntimeError("already gone")


async def test_all_files_of_the_project_go_and_others_stay(monkeypatch):
    many = [f"studio/{PROJECT}/uploads/{i:04}.step" for i in range(1203)]
    other = {f"studio/{PROJECT}2/a.step", f"{OWNER}/other/r/a.step"}
    store = Store(monkeypatch, [*many, f"studio/{PROJECT}/job/preview.glb", f"{OWNER}/{PROJECT}/run/hash/reports/a.csv", *other])
    assert await projects.delete_project(PROJECT, OWNER) is True
    assert store.files == other
    assert store.order[:2] == ["delete_project", "destroy box"]


async def test_files_that_stay_behind_are_reported(monkeypatch):
    store = Store(monkeypatch, [f"studio/{PROJECT}/a.glb", f"{OWNER}/{PROJECT}/b.step"], broken="studio/")
    assert await projects.delete_project(PROJECT, OWNER) is False
    assert store.files == {f"studio/{PROJECT}/a.glb"}


async def test_nothing_is_removed_when_the_database_refuses(monkeypatch):
    store = Store(monkeypatch, [f"studio/{PROJECT}/a.glb"])

    async def busy(name, data):
        if name == "project_for":
            return [{"id": PROJECT, "owner_id": OWNER}]
        raise HTTPException(409, "This project is still working.")
    monkeypatch.setattr(db, "rpc", busy)
    with pytest.raises(HTTPException):
        await projects.delete_project(PROJECT, OWNER)
    assert store.files and not store.order
