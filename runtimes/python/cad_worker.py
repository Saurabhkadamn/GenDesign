"""CAD worker for private servers. It takes jobs from a shared folder.

In the container it runs with no network and hands every job to ``control.py``,
which drops privileges before any generated code runs. ``--no-isolation`` runs
jobs as the current user instead; use it only for development on your own
machine, because generated code then has your permissions.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid

HERE = Path(__file__).resolve().parent
OUTPUT = re.compile(r"[A-Za-z][A-Za-z0-9_-]*\.(step|glb|json|csv|svg|pdf|dxf|igs|brep|stl|3mf|obj|zip)")
LIMIT = 40 * 1024 * 1024


def write(path, value):
    temporary = path.with_name(f".{uuid.uuid4().hex}.tmp")
    temporary.write_text(json.dumps(value), encoding="utf-8")
    patiently(lambda: os.replace(temporary, path))


def patiently(action):
    """Windows refuses to read or delete a file for a moment while the other side has it open."""
    for attempt in range(40):
        try:
            return action()
        except PermissionError:
            if attempt == 39:
                raise
            time.sleep(0.05)


def remove(path):
    patiently(lambda: path.unlink(missing_ok=True))


def load(path):
    return json.loads(patiently(lambda: path.read_text(encoding="utf-8")))


def claim(root):
    """Oldest waiting job. Renaming is atomic, so two workers never take the same one."""
    waiting = []
    for path in (root / "boxes").glob("*/request.json"):
        try:
            waiting.append((path.stat().st_mtime, path))
        except FileNotFoundError:
            pass
    for _, path in sorted(waiting):
        try:
            os.rename(path, path.with_name("running.json"))
            return path.parent
        except (FileNotFoundError, FileExistsError, PermissionError):
            continue
    return None


def watch(command, box, seconds, beat, **options):
    """Run a child; stop it on time-out or when the API asks for it."""
    child, end = subprocess.Popen(command, **options), time.monotonic() + seconds
    while child.poll() is None:
        beat()
        if (box / "cancel").exists() or time.monotonic() > end:
            timed_out = not (box / "cancel").exists()
            if os.name == "nt":  # end the calculation processes it started as well
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(child.pid)], capture_output=True)
            child.kill()
            child.wait()
            return 124 if timed_out else 130, timed_out
        try:
            child.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            pass
    return child.returncode, False


def isolated(box, request, beat):
    """One job through the privileged supervisor and its private /job folder."""
    control = [sys.executable, "-I", str(HERE / "control.py")]
    subprocess.run([*control, "prepare"], check=True, capture_output=True, timeout=60)
    shutil.copytree(box / "workspace", "/job/workspace", dirs_exist_ok=True, symlinks=False)
    for path in Path("/job/workspace").rglob("*"):
        path.chmod(0o755 if path.is_dir() else 0o444)
    with (box / "worker.log").open("wb") as log:
        watch([*control, "execute", "--operation", request["operation"], "--timeout", str(request["timeout"]),
               "--path", request["path"], *(["--request-key", request["requestKey"]] if request["requestKey"] else [])],
              box, request["timeout"] + 30, beat, stdout=log, stderr=log)
    subprocess.run([*control, "cancel"], check=True, capture_output=True, timeout=60)
    try:
        receipt = json.loads(Path("/job/receipt.json").read_text())
    except FileNotFoundError:
        detail = (box / "worker.log").read_text(errors="replace")[-2000:]
        raise RuntimeError("The CAD supervisor stopped without a receipt. " + detail) from None
    return receipt, Path("/job/output")


def direct(box, request, beat, root):
    work = box / "private-output"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    started = time.monotonic()
    identity = json.loads((box / "workspace/identity.json").read_text())
    keep = {k: v for k, v in os.environ.items() if k.upper() in
            {"PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "LANG"}}
    with (box / "worker.log").open("wb") as log:
        code, timed_out = watch(
            [sys.executable, "-I", "-u", "-X", "faulthandler", str(HERE / "forma_runtime.py"), request["operation"],
             "--root", str(box / "workspace"), "--output", str(work), *(["--path", request["path"]] if request["path"] else [])],
            box, request["timeout"], beat, stdout=log, stderr=log, stdin=subprocess.DEVNULL, cwd=box / "workspace",
            env={**keep, "MPLBACKEND": "Agg", "OPENBLAS_NUM_THREADS": "2", "OMP_NUM_THREADS": "2",
                 "FORMA_CACHE_DIR": str(root / "cache")})
    log = (box / "worker.log").read_bytes()[-8000:].decode("utf-8", errors="replace")
    reason = f"CAD worker exceeded its {request['timeout']}-second deadline." if timed_out else f"CAD worker exited with code {code}."
    return {"identity": identity, "exitCode": code, "timedOut": timed_out, "clean": True,
            "elapsedMs": (time.monotonic() - started) * 1000, "requestKey": request["requestKey"],
            "diagnostic": f"{reason}\n{log}" if code else ""}, work


def serve(box, root, isolation, beat):
    request = load(box / "running.json")
    try:
        receipt, output = isolated(box, request, beat) if isolation else direct(box, request, beat, root)
        for path in sorted(output.iterdir()):
            info = path.lstat()
            if OUTPUT.fullmatch(path.name) and stat.S_ISREG(info.st_mode) and 0 < info.st_size <= LIMIT:
                shutil.copyfile(path, box / "output" / path.name, follow_symlinks=False)
    except Exception as exc:
        receipt = {"identity": {}, "exitCode": 1, "timedOut": False, "clean": False, "elapsedMs": 0,
                   "requestKey": request["requestKey"], "diagnostic": f"CAD worker could not run this job: {exc}"[:4000]}
    receipt["processId"] = request["id"]
    write(box / "receipt.json", receipt)
    remove(box / "running.json")
    print(f"{box.name}: {request['operation']} finished with code {receipt['exitCode']}", flush=True)


def recover(root):
    """After a restart, a job that was running can never finish; say so."""
    for path in (root / "boxes").glob("*/running.json"):
        request = load(path)
        write(path.with_name("receipt.json"), {
            "identity": {}, "exitCode": 1, "timedOut": False, "clean": True, "elapsedMs": 0, "processId": request["id"], "lost": True,
            "requestKey": request["requestKey"], "diagnostic": "The CAD worker restarted during this job. Run it again."})
        remove(path)


def clear_old_cache(folder, days=14):
    if folder.is_dir():
        for scope in folder.iterdir():
            if scope.is_dir() and scope.stat().st_mtime < time.time() - days * 86400:
                shutil.rmtree(scope, ignore_errors=True)


# Inside this container only. The version file stays in the shared folder when the server restarts, so an
# API that starts first still reads the right version. After an update only this file tells that the new one is written.
READY = Path("/run/cad-ready")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=os.environ.get("FORMA_WORK_DIR"))
    parser.add_argument("--no-isolation", action="store_true")
    parser.add_argument("--single", action="store_true", help="only this worker uses the folder; clean up after a crash")
    args = parser.parse_args()
    if not args.root:
        parser.error("Set --root or FORMA_WORK_DIR")
    if not args.no_isolation and not (os.name == "posix" and os.geteuid() == 0):
        parser.error("The isolated worker runs in its container. On a development machine use --no-isolation.")
    (args.root / "boxes").mkdir(parents=True, exist_ok=True)
    (args.root / "workers").mkdir(exist_ok=True)
    alive, last = args.root / "workers" / f"{uuid.uuid4().hex}.alive", [0.0]

    def beat():
        if time.monotonic() - last[0] > 5:
            alive.touch()
            last[0] = time.monotonic()
    if args.single:
        recover(args.root)
    if not args.no_isolation:
        READY.unlink(missing_ok=True)
        # the API puts this identity in every request; the supervisor checks it
        ready = subprocess.run([sys.executable, "-I", str(HERE / "control.py"), "prepare"], check=True, capture_output=True, timeout=120)
        version = args.root / "runtime-version.new"
        version.write_text(json.loads(ready.stdout)["runtimeVersion"], encoding="utf-8")
        version.chmod(0o644)
        version.replace(args.root / "runtime-version")
        READY.touch()
    clear_old_cache(args.root / "cache" if args.no_isolation else Path("/job/cache"))
    print("CAD worker ready", flush=True)
    try:
        while True:
            beat()
            box = claim(args.root)
            if box:
                serve(box, args.root, not args.no_isolation, beat)
            else:
                time.sleep(0.1)
    except KeyboardInterrupt:
        pass
    finally:
        alive.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
