"""Watch/process an inbox folder of raw clips once or continuously."""

from __future__ import annotations

import argparse
import html
import json
import os
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

from eyecanndy import autoedit, autoplan, core, media, music, preflight
from eyecanndy.errors import UserError

VIDEO = {".mp4", ".mov", ".mkv", ".m4v", ".webm"}
LEDGER = ".eyecanndy-inbox.json"
LOCK = ".eyecanndy-inbox.lock"
WORK = ".eyecanndy"
MARK = "_edit"
FAILED_MARK = f"{MARK}_FAILED-GATES"
SETTLE_S = 20.0


def _read(folder: Path) -> dict:
    p = folder / LEDGER
    if not p.is_file():
        return {"version": 1, "files": []}
    try:
        ledger = json.loads(p.read_text(encoding="utf-8"))
        if all(isinstance(r["file"], str) and isinstance(r["sha256"], str) and isinstance(r["status"], str) for r in ledger["files"]):
            return ledger
    except (OSError, ValueError, KeyError, TypeError):
        pass
    raise UserError(f"the list of finished recordings cannot be read: {p}. Move it away to start a new one; every recording in the folder is then edited again.")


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
    try:
        p.write_text(json.dumps({"pid": os.getpid(), "t": time.time()}), encoding="utf-8")
    except OSError as exc:
        raise UserError(f"cannot write into the folder {folder}: {exc.strerror}") from exc
    return True


def _named_as_result(p: Path) -> bool:
    return p.stem.endswith((MARK, FAILED_MARK))


def candidates(folder: Path) -> list[Path]:
    """The videos in the folder that are not named like a finished edit."""
    return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO and not p.name.startswith(".") and not _named_as_result(p))


def _result_name(folder: Path, raw: Path, row: dict, verified: bool) -> str:
    """NAME_edit.mp4, or NAME-1a2b3c4d_edit.mp4 when that file belongs to another recording."""
    mark = MARK if verified else FAILED_MARK
    name = f"{raw.stem}{mark}.mp4"
    if (folder / name).exists() and row.get("output") != name:
        return f"{raw.stem}-{row['sha256'][:8]}{mark}.mp4"
    return name


def _drop_old_result(folder: Path, row: dict, name: str) -> None:
    """A second try replaces the result of the first one, unless somebody changed that file."""
    old = folder / (row.get("output") or "")
    if row.get("output") not in (None, name) and old.is_file() and autoedit._sha(old) == row.get("output_sha256"):
        old.unlink()
        old.with_suffix(".html").unlink(missing_ok=True)


def _edit(folder: Path, raw: Path, row: dict, runner: Callable[..., dict], opts: dict) -> dict:
    """Edit one recording and put the result next to it. Returns the row for the report."""
    rec = runner(raw, folder / row["work"], **opts)
    if not rec.get("output"):
        raise UserError("; ".join(rec.get("plan_errors") or []) or f"no video was made ({rec.get('status')})")
    verified = rec.get("status") in autoedit.VERIFIED
    name = _result_name(folder, raw, row, verified)
    shutil.copyfile(rec["output"], folder / name)
    page = Path(rec["output"]).parent / "review.html"
    if page.is_file():
        text = page.read_text(encoding="utf-8").replace(f'src="{html.escape(Path(rec["output"]).name)}"', f'src="{html.escape(quote(name))}"')
        (folder / name).with_suffix(".html").write_text(text, encoding="utf-8")
    _drop_old_result(folder, row, name)
    rounds = rec.get("rounds") or []
    row.update({"status": rec.get("status") or "UNKNOWN", "output": name, "output_sha256": autoedit._sha(folder / name), "rounds": len(rounds)})
    failing = rounds[-1].get("failing") if rounds and not verified else None
    return {
        "file": raw.name,
        "status": row["status"],
        "output": name,
        **({"failing": failing} if failing else {}),
        **({"warnings": rec["warnings"]} if rec.get("warnings") else {}),
    }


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
        made = {r.get("output") for r in ledger["files"]}
        for p in sorted(folder.iterdir()):
            if p.suffix.lower() in VIDEO and _named_as_result(p) and p.name not in made and not p.name.startswith("."):
                report["skipped"].append({"file": p.name, "why": f"named like a finished edit ({MARK}). Rename it to have it edited"})
        for raw in candidates(folder):
            try:
                # A camera with a wrong clock dates its files into the future; they are not still being copied.
                if abs(time.time() - raw.stat().st_mtime) < settle_s:
                    report["waiting"].append(raw.name)
                    continue
                sha = autoedit._sha(raw)
            except OSError as exc:
                report["failed"].append({"file": raw.name, "error": f"the file cannot be read ({exc.strerror})"})
                continue
            if any(r.get("output_sha256") == sha for r in ledger["files"]):
                report["skipped"].append({"file": raw.name, "why": "a finished edit from this folder"})
                continue
            row = next((r for r in ledger["files"] if r["sha256"] == sha), None)
            again = row is not None and (row["status"] == "STARTED" or (retry and row["status"] not in autoedit.VERIFIED))
            if row is not None and not again:
                why = row["status"] if row["file"] == raw.name else f"same recording as {row['file']}"
                report["skipped"].append({"file": raw.name, "why": why, **({"error": row["error"]} if row.get("error") else {})})
                continue
            if row is None:
                row = {"file": raw.name, "sha256": sha, "bytes": raw.stat().st_size}
                ledger["files"].append(row)
            row.update(
                {
                    "file": raw.name,
                    "status": "STARTED",
                    "work": (Path(WORK) / f"{raw.stem}-{sha[:8]}").as_posix(),
                    "options": opts or {},
                    "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
                }
            )
            row.pop("error", None)
            _write(folder, ledger)
            t0 = time.time()
            try:
                report["done"].append(_edit(folder, raw, row, runner, opts or {}))
            except Exception as exc:  # noqa: BLE001 - one bad recording must not keep the others from being edited
                row.update({"status": "FAILED", "error": str(exc) if isinstance(exc, UserError) else f"{type(exc).__name__}: {exc}"})
                report["failed"].append({"file": raw.name, "error": row["error"]})
            row["seconds"] = round(time.time() - t0, 1)
            _write(folder, ledger)
        return report
    finally:
        (folder / LOCK).unlink(missing_ok=True)


def _autoedit(raw: Path, out: Path, fmt: str = "story", **choices) -> dict:
    profile = Path(autoedit.__file__).resolve().parent / "styles" / "profile.json"
    return autoedit.run(raw, out, 0.0, None, choices.pop("size", None), profile, 3, fmt, **choices)


def main(argv: list[str] | None = None, runner: Callable[..., dict] | None = None) -> int:
    niches = sorted(autoplan.NICHES)
    ap = argparse.ArgumentParser(prog="eyecanndy inbox", description="Edit every new recording in a folder once. The results are written next to the recordings.")
    ap.add_argument("folder", type=Path, help="folder with recordings (.mp4, .mov, .mkv, .m4v, .webm); folders inside it are not read")
    ap.add_argument("--niche", choices=niches, help="use the first preset for a kind of work (default creator)")
    ap.add_argument("--format", choices=sorted(autoplan.FORMATS), help="preset for every recording; wins over --niche")
    ap.add_argument("--music", help="'synth', 'none' or an audio file you may use (default none)")
    ap.add_argument("--transition", choices=[*sorted(core.TRANSITIONS), "mix", "none"], help="at cuts; without it the preset decides")
    ap.add_argument("--size", help="WIDTHxHEIGHT; default: the size of the preset, 1080x1920 for most")
    ap.add_argument("--broll", action="store_true", help="footage without speech: no speech recognition, no person cut-out")
    ap.add_argument("--allow-silent", action="store_true", help="accept videos without any sound")
    ap.add_argument("--language", help="language that is spoken, for example tr or en; without it the language is detected")
    ap.add_argument("--whisper", metavar="MODEL", help="speech model, for example small or large-v3-turbo; default: your saved setting")
    ap.add_argument("--retry", action="store_true", help="try the recordings again that failed before, or whose edit failed a check")
    ap.add_argument("--watch", type=float, metavar="SECONDS", help="keep running and look for new recordings every SECONDS (at least 5)")
    a = ap.parse_args(argv)
    if not a.folder.is_dir():
        raise UserError(f"this is not a folder: {a.folder}")
    # A wrong option or a missing part would fail every recording, so it is said once, before the first.
    opts: dict = {"fmt": a.format or autoplan.suggest(a.niche or "creator")[0]}
    if track := music.resolve(a.music):
        opts["music_src"] = track
    if a.size:
        opts["size"] = "x".join(str(v) for v in autoedit.parse_size(a.size))
    language = a.language.strip().lower() if a.language else None
    opts |= {k: v for k, v in {"transition": a.transition, "broll": a.broll, "allow_silent": a.allow_silent, "language": language, "whisper": a.whisper}.items() if v}
    if runner is None:
        media.require("ffmpeg", "ffprobe")
        preflight.require_renderer()
        if not a.broll:
            preflight.require_ml()
    retry = a.retry
    while True:
        report = process(a.folder, runner or _autoedit, opts, retry)
        print(json.dumps(report, indent=1, ensure_ascii=False), flush=True)
        if not a.watch:
            return 1 if report["failed"] or any(r["status"] not in autoedit.VERIFIED for r in report["done"]) else 0
        retry = False  # once: a recording that fails every time would otherwise be edited forever
        time.sleep(max(5.0, a.watch))


if __name__ == "__main__":
    raise SystemExit(main())
