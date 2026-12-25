"""Is a version of a design finished, and is it worse than another one?

Only facts of the geometry engine count here, never what the assistant says about them.
A version that is worse than the open one is kept, but it does not take its place.
"""
import re

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")


def facts(report) -> dict:
    """The small part of a report that a comparison needs."""
    clash = report.get("interference") or {}
    return {"ok": bool(report.get("ok")),
            "checks": {c["id"]: {k: c.get(k) for k in ("name", "status", "expression")} for c in report.get("checks") or []},
            "clashes": [{"pair": sorted((c["a"], c["b"])), "names": c.get("names") or [c["a"], c["b"]], "allowed": bool(c.get("allowed"))}
                        for c in clash.get("clashes") or []],
            "clashCheck": clash.get("status"),
            # None: an older report says that pairs were left out, but not which.
            "untested": None if clash.get("status") == "not_checked" and "untested" not in clash
            else [sorted(pair) for pair in clash.get("untested") or []],
            "calculations": {c["id"]: bool(c.get("ok", True)) for c in report.get("calculations") or []},
            "things": sorted({*(report.get("parameters") or {}), *(report.get("bodies") or {}), *(f["id"] for f in report.get("features") or []),
                              *(i["id"] for i in report.get("instances") or []), *(c["id"] for c in report.get("calculations") or [])})}


def open_points(now) -> list[str]:
    """What is still not shown to be right. An empty list means that every test this design has was passed."""
    out = [] if now["ok"] else ["Some features fail."]
    out += [f"The check '{c['name']}' {'fails' if c['status'] == 'failed' else 'could not be tested'}."
            for c in now["checks"].values() if c["status"] != "passed"]
    out += [f"{c['names'][0]} and {c['names'][1]} overlap." for c in now["clashes"] if not c["allowed"]]
    if now["clashCheck"] == "not_checked":
        out.append(f"{len(now['untested'])} pairs of parts were not tested for overlap." if now["untested"] and len(now["untested"]) > 1
                   else "Not all parts were tested for overlap.")
    out += [f"The calculation '{name}' has an error." for name, ok in now["calculations"].items() if not ok]
    return out if out or now["checks"] else ["The design has no checks, so only its shape was tested."]


def _removed_with_its_subject(check, before, after) -> bool:
    gone = set(before["things"]) - set(after["things"])
    return bool(gone & set(NAME.findall(check.get("expression") or "")))


def worse(before, after) -> list[str]:
    """Why `after` is worse than `before`, or nothing. New parts and new checks do not count: they are unfinished, not worse."""
    if not before or not before["ok"]:
        return []
    if not after["ok"]:
        return ["Some features fail."]
    failed, better, untested, tested = [], 0, [], 0
    for key, old in before["checks"].items():
        new = after["checks"].get(key)
        if new is None:
            if old["status"] == "passed" and not _removed_with_its_subject(old, before, after):
                failed.append(f"The check '{old['name']}' was removed.")
        elif old["status"] != "failed" and new["status"] == "failed":
            failed.append(f"The check '{new['name']}' fails now.")
        elif old["status"] == "failed" and new["status"] == "passed":
            better += 1
        elif old["status"] == "passed" and new["status"] != "passed":
            untested.append(f"The check '{new['name']}' can no longer be tested.")
        elif old["status"] not in ("passed", "failed") and new["status"] == "passed":
            tested += 1
    overlap = [{tuple(c["pair"]): c for c in side["clashes"] if not c["allowed"]} for side in (before, after)]
    known, still = set(before["things"]), set(after["things"])
    before_open, after_open = ({tuple(p) for p in side["untested"] or []} for side in (before, after))
    failed += [f"{c['names'][0]} and {c['names'][1]} overlap now." for pair, c in overlap[1].items()
               if pair not in overlap[0] and known.issuperset(pair) and pair not in before_open]
    for pair, c in overlap[0].items():
        if pair in overlap[1] or not still.issuperset(pair):
            continue
        if after["untested"] is None or pair in after_open:  # a clash that was not looked for again is not solved
            untested.append(f"The overlap of {c['names'][0]} and {c['names'][1]} was not tested again.")
        else:
            better += 1
    if len(failed) != better:
        return failed if len(failed) > better else []
    untested += [f"The calculation '{name}' has an error now." for name, ok in before["calculations"].items()
                 if ok and after["calculations"].get(name) is False]
    return untested if len(untested) > tested else []


def notes(before, after) -> list[str]:
    """Changes to the tests themselves. They can make a design pass without making it better, so a person should see them."""
    if not before:
        return []
    out = []
    for key, old in before["checks"].items():
        new = after["checks"].get(key)
        if new is None:
            out.append(f"The check '{old['name']}' was removed.")
        elif new["expression"] != old["expression"]:
            out.append(f"The rule of the check '{new['name']}' was changed from {old['expression']} to {new['expression']}.")
    was = {tuple(c["pair"]) for c in before["clashes"] if c["allowed"]}
    return out + [f"The overlap of {c['names'][0]} and {c['names'][1]} was marked as intended." for c in after["clashes"]
                  if c["allowed"] and tuple(c["pair"]) not in was]


def verdict(before, after, opened=True, why=()) -> dict:
    """What the history shows beside a version."""
    return {"open": open_points(after), "notes": notes(before, after), "opened": opened, "why": list(why)}
