"""Watch/process an inbox folder of raw clips once or continuously."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from collections.abc import Callable
from pathlib import Path

VIDEO = {".mp4", ".mov", ".mkv", ".m4v", ".webm"}
LEDGER = ".eyecanndy-inbox.json"
LOCK = ".eyecanndy-inbox.lock"
WORK = ".eyecanndy"
MARK = "_edit"
SETTLE_S = 20.0


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _read(folder: Path) -> dict:
    p = folder / LEDGER
    if not p.is_file():
        return {"version": 1, "files": []}
    return json.loads(p.read_text(encoding="utf-8"))


def _write(folder: Path, ledger: dict) -> None:
    tmp = folder / (LEDGER + ".tmp")
    tmp.write_text(json.dumps(ledger, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, folder / LEDGER)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OSError):
        return True
    return True


def _lock(folder: Path) -> bool:
    p = folder / LOCK
    if p.is_file():
        try:
            held = json.loads(p.read_text(encoding="utf-8"))
            if _alive(int(held["pid"])):
                return False
        except (ValueError, KeyError, TypeError):
            pass
    p.write_text(json.dumps({"pid": os.getpid(), "t": time.time()}), encoding="utf-8")
    return True


def candidates(folder: Path) -> list[Path]:
    return sorted(
        p
        for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in VIDEO and not p.name.startswith(".") and MARK not in p.stem
    )


def process(
    folder: Path,
    runner: Callable[..., dict],
    opts: dict | None = None,
    retry: bool = False,
    settle_s: float = SETTLE_S,
) -> dict:
    folder = folder.resolve()
    report: dict = {"folder": str(folder), "done": [], "failed": [], "skipped": [], "waiting": [], "busy": False}
    if not _lock(folder):
        report["busy"] = True
        return report
    try:
        ledger = _read(folder)
        for raw in candidates(folder):
            if time.time() - raw.stat().st_mtime < settle_s:
                report["waiting"].append(raw.name)
                continue
            sha = _sha(raw)
            row = next((r for r in ledger["files"] if r["sha256"] == sha), None)
            again = row is not None and (row["status"] == "STARTED" or (row["status"] == "FAILED" and retry))
            if row is not None and not again:
                why = row["status"] if row["file"] == raw.name else f"same recording as {row['file']}"
                report["skipped"].append({"file": raw.name, "why": why})
                continue
            if row is None:
                row = {"file": raw.name, "sha256": sha, "bytes": raw.stat().st_size}
                ledger["files"].append(row)
            work = Path(WORK) / f"{raw.stem}-{sha[:8]}"
            row.update(
                {
                    "file": raw.name,
                    "status": "STARTED",
                    "work": work.as_posix(),
                    "options": opts or {},
                    "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
                }
            )
            row.pop("error", None)
            _write(folder, ledger)
            t0 = time.time()
            try:
                rec = runner(raw, folder / work, **(opts or {}))
                ok = rec.get("status") == "OFFLINE_VERIFIED"
                name = f"{raw.stem}{MARK}" + ("" if ok else "_FAILED-GATES")
                shutil.copyfile(rec["output"], folder / f"{name}.mp4")
                page = Path(rec["output"]).parent / "review.html"
                if page.is_file():
                    shutil.copyfile(page, folder / f"{name}.html")
                row.update(
                    {
                        "status": rec.get("status") or "UNKNOWN",
                        "output": f"{name}.mp4",
                        "rounds": len(rec.get("rounds", [])),
                    }
                )
                report["done"].append({"file": raw.name, "status": row["status"], "output": row["output"]})
            except (OSError, RuntimeError, ValueError, KeyError, TypeError) as e:
                row.update({"status": "FAILED", "error": f"{type(e).__name__}: {e}"})
                report["failed"].append({"file": raw.name, "error": row["error"]})
            row["seconds"] = round(time.time() - t0, 1)
            _write(folder, ledger)
        return report
    finally:
        (folder / LOCK).unlink(missing_ok=True)


def _autoedit(
    raw: Path,
    out: Path,
    fmt: str = "story",
    music_src: str | None = None,
    transition: str | None = None,
    rounds: int = 3,
    size: str = "1080x1920",
) -> dict:
    from eyecanndy import autoedit

    profile = Path(autoedit.__file__).resolve().parent / "styles" / "profile.json"
    return autoedit.run(raw, out, 0.0, None, size, profile, rounds, fmt, None, music_src, transition)


def main(argv: list[str] | None = None, runner: Callable[..., dict] | None = None) -> int:
    from eyecanndy import autoplan, core

    ap = argparse.ArgumentParser(description="Edit every new recording dropped into a folder once.")
    ap.add_argument("folder", type=Path)
    ap.add_argument("--niche")
    ap.add_argument("--format", choices=sorted(autoplan.FORMATS))
    ap.add_argument("--music", help="'synth' or path to licensed audio")
    ap.add_argument("--transition", choices=[*sorted(core.TRANSITIONS), "mix"])
    ap.add_argument("--retry", action="store_true")
    ap.add_argument("--watch", type=float, metavar="SECONDS")
    a = ap.parse_args(argv)
    if not a.folder.is_dir():
        print(f"inbox: {a.folder} is not a folder", file=sys.stderr)
        return 2
    opts: dict = {"fmt": a.format or autoplan.suggest(a.niche or "creator")[0]}
    if a.music:
        opts["music_src"] = a.music
    if a.transition:
        opts["transition"] = a.transition
    while True:
        report = process(a.folder, runner or _autoedit, opts, a.retry)
        print(json.dumps(report, indent=1, ensure_ascii=False), flush=True)
        if not a.watch:
            return 1 if report["failed"] else 0
        time.sleep(max(5.0, a.watch))


if __name__ == "__main__":
    raise SystemExit(main())
