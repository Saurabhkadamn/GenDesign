"""CAD execution on private servers through a shared folder.

The API only writes requests and reads results. A separate worker with no
network access (``runtimes/python/cad_worker.py``) picks the requests up, so
generated code never runs inside the API here either.

Each build environment is one folder: ``workspace/`` (input), ``request.json``,
``output/`` and ``receipt.json``.
"""
import asyncio
import json
import os
import re
import shutil
import stat
import time
import uuid
from pathlib import Path

from .execution import MAX_FILE, ExecutionFailure, SandboxExpired, filename, validate_command, validate_files

WORKER_SILENCE, SECOND_LOOK = 60, 15
LONGEST = 7200  # the owner of the server decides with FORMA_CAD_SECONDS; the worker checks it again
_silent_since: dict[str, float] = {}


def write(path: Path, value: dict):
    """The worker must never see half a file."""
    temporary = path.with_name(f".{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(value), encoding="utf-8")
    for attempt in range(20):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:  # Windows: the other side is reading it
            if attempt == 19:
                raise
            time.sleep(0.05)


def remove(path: Path):
    """Windows refuses to delete a file while the other side is reading it."""
    for attempt in range(20):
        try:
            return path.unlink(missing_ok=True)
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


class FolderExecutor:
    def __init__(self, root: str):
        if not root:
            raise ExecutionFailure("Set FORMA_WORK_DIR to the folder shared with the CAD worker.")
        self.root = Path(root)

    def box(self, name: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,120}", name):
            raise ExecutionFailure("Invalid build environment name")
        path = self.root / "boxes" / name
        try:
            expires = json.loads((path / "box.json").read_text(encoding="utf-8"))["expires"]
        except (FileNotFoundError, ValueError, KeyError):
            raise SandboxExpired("The build environment expired or stopped.") from None
        if expires < time.time():
            raise SandboxExpired("The build environment expired or stopped.")
        return path

    def _create(self, name, lifetime):
        path = self.root / "boxes" / name
        path.mkdir(parents=True, exist_ok=True)
        write(path / "box.json", {"expires": time.time() + lifetime})
        self._remove_expired(path)
        return name

    def _remove_expired(self, keep):
        """Finished environments hold private designs; do not let them pile up."""
        for path in (self.root / "boxes").iterdir():
            try:
                expired = json.loads((path / "box.json").read_text(encoding="utf-8"))["expires"] < time.time() - 60
            except (OSError, ValueError, KeyError):
                continue
            if expired and path != keep and not (path / "running.json").exists():
                shutil.rmtree(path, ignore_errors=True)

    async def create(self, name, lifetime=1800):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,120}", name):
            raise ExecutionFailure("Invalid build environment name")
        return await asyncio.to_thread(self._create, name, lifetime)

    async def is_running(self, name):
        self.box(name)
        return True

    def _stage(self, name, files):
        box = self.box(name)
        if (box / "running.json").exists():
            raise ExecutionFailure("A CAD command is already running in this environment")
        for item in ("request.json", "receipt.json", "cancel"):
            remove(box / item)
        for item in ("workspace", "output"):
            shutil.rmtree(box / item, ignore_errors=True)
            (box / item).mkdir()
        for path, data in files.items():
            target = box / "workspace" / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)

    async def stage(self, name, files):
        validate_files(files)
        if (self.box(name) / "running.json").exists():
            await self.cancel(name)  # left over from a restart; the hosted runner stops leftovers here too
        await asyncio.to_thread(self._stage, name, files)

    async def start_execution(self, name, operation, timeout, path="", request_key=""):
        validate_command(operation, timeout, request_key, LONGEST)
        if path and not re.fullmatch(r"calculations/[A-Za-z0-9_/-]+\.py", path):
            raise ExecutionFailure("Invalid calculation path")
        box = self.box(name)
        if (box / "receipt.json").exists():
            raise ExecutionFailure("A prior CAD receipt must be inspected before starting another command")
        if (box / "request.json").exists() or (box / "running.json").exists():
            raise ExecutionFailure("A CAD command is already running; inspect its process identity")
        process = uuid.uuid4().hex
        write(box / "request.json", {"id": process, "operation": operation, "timeout": timeout, "path": path,
                                     "requestKey": request_key, "created": time.time()})
        return {"sandbox": name, "processId": process, "status": "running"}

    def _receipt(self, name, request_key=""):
        try:
            receipt = json.loads((self.box(name) / "receipt.json").read_text(encoding="utf-8"))
        except (FileNotFoundError, PermissionError):
            return None
        if request_key and receipt.get("requestKey") != request_key:
            raise ExecutionFailure("CAD receipt belongs to another operation")
        return receipt

    def _command(self, name):
        # The worker takes a job by renaming request.json to running.json. That can happen between
        # two looks, so look for running.json again before saying that there is no job.
        for item in ("running.json", "request.json", "running.json"):
            try:
                return json.loads((self.box(name) / item).read_text(encoding="utf-8"))
            except (FileNotFoundError, PermissionError):
                continue
        return None

    async def inspect_execution(self, name, process_id, request_key=""):
        receipt = self._receipt(name, request_key)
        if receipt:
            return {"status": "complete", "processId": process_id, "receipt": receipt}
        if self._command(name):
            self.worker_seen()
            return {"status": "running", "processId": process_id}
        for _ in range(10):  # it may have just finished, or Windows may hold a file for a moment
            receipt = self._receipt(name, request_key)
            if receipt:
                return {"status": "complete", "processId": process_id, "receipt": receipt}
            if self._command(name):
                return {"status": "running", "processId": process_id}
            await asyncio.sleep(0.05)
        return {"status": "failed", "processId": process_id, "exitCode": None}

    def worker_seen(self):
        """A stopped worker must be reported, not waited for in silence."""
        beats = [p.stat().st_mtime for p in (self.root / "workers").glob("*.alive")] if (self.root / "workers").is_dir() else []
        if beats and max(beats) >= time.time() - WORKER_SILENCE:
            _silent_since.pop(str(self.root), None)
            return
        # After the computer wakes from sleep the last sign is old, but the worker is fine. Give it a moment.
        if time.monotonic() - _silent_since.setdefault(str(self.root), time.monotonic()) > SECOND_LOOK:
            _silent_since.pop(str(self.root))
            raise ExecutionFailure("No CAD worker is running. Start the cad-worker service, then try again.")

    async def list_execution_processes(self, name):
        command = self._command(name)
        return [{"processId": command["id"], "status": "running",
                 "args": ["cad_worker", "execute", "--request-key", command["requestKey"]]}] if command else []

    async def find_execution(self, name, request_key):
        if not re.fullmatch(r"[a-f0-9]{64}", request_key):
            raise ExecutionFailure("Invalid CAD operation request key")
        found = self._command(name) or self._receipt(name)
        if not found or found.get("requestKey") != request_key:
            raise ExecutionFailure("CAD start outcome is ambiguous; inspect the sandbox before replay")
        return found.get("id") or found.get("processId")

    async def execute(self, name, operation, timeout, path=""):
        started = await self.start_execution(name, operation, timeout, path)
        deadline, delay = time.monotonic() + timeout + 600, 0.05  # it may wait behind other designs
        while time.monotonic() < deadline:
            state = await self.inspect_execution(name, started["processId"])
            if state["status"] == "failed" or state["status"] == "complete" and state["receipt"].get("lost"):
                raise SandboxExpired("The CAD worker stopped during the command.")
            if state["status"] == "complete":
                return state["receipt"]
            await asyncio.sleep(delay)
            delay = min(delay * 1.5, 1)
        raise ExecutionFailure("The CAD worker did not finish this request")

    async def inspect(self, name):
        receipt = self._receipt(name)
        if not receipt:
            raise ExecutionFailure("The CAD command has not finished")
        return receipt

    async def read(self, name, value):
        path = self.box(name) / "output" / filename(value)
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_FILE:
            raise ExecutionFailure("Invalid output file")
        return await asyncio.to_thread(path.read_bytes)

    async def cancel(self, name):
        box = self.box(name)
        (box / "cancel").touch()
        remove(box / "request.json")
        for _ in range(100):
            if not (box / "running.json").exists():
                return
            await asyncio.sleep(0.1)
        raise ExecutionFailure("The CAD worker did not stop the command")

    async def destroy(self, name):
        try:
            box = self.box(name)
        except SandboxExpired:
            return
        if (box / "running.json").exists():
            await self.cancel(name)
        await asyncio.to_thread(shutil.rmtree, box, True)
