"""Unified CLI for Eyecanndy Studio (`eyecanndy <subcommand>` / `python3 -m eyecanndy`)."""

from __future__ import annotations

import argparse
import difflib
import json
import math
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from eyecanndy import (
    __version__,
    atlas_bridge,
    autocut,
    autoedit,
    autoplan,
    build,
    core,
    effects,
    faces,
    flash_screen,
    inbox,
    parity,
    qc,
    rea_bridge,
    realtor,
    resolve_handoff,
    review,
    skills_cli,
    station,
    still,
    studio,
)
from eyecanndy.errors import UserError


def _cmd_atlas(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="eyecanndy atlas",
        description="Look up 227 film techniques. The atlas is written in English, so use English words.",
    )
    sub = ap.add_subparsers(dest="sub", required=True, metavar="{search,show,plan}")
    s = sub.add_parser("search", help="find techniques by words, family or role")
    s.add_argument("query", nargs="*", metavar="WORDS", help="English words; without any, every entry is listed")
    s.add_argument(
        "--family",
        help='"camera move", composition, edit/transition, grade/texture, lens/optics, practical/in-camera, speed/time or VFX/compositing',
    )
    s.add_argument("--role", help="hook, transition, payoff, loop or none")
    s.add_argument("--ffmpeg", action="store_true", help="only techniques that eyecanndy effect apply can run")
    s.add_argument("--limit", type=int, default=20, metavar="N", help="show at most N (default 20); total says how many there are")
    sh = sub.add_parser("show", help="print one entry in full")
    sh.add_argument("id", nargs="+", metavar="NAME", help="id, name or alias")
    p = sub.add_parser("plan", help="find the techniques an editing sentence names")
    p.add_argument("brief", nargs="+", metavar="SENTENCE", help="what should happen, with English technique names")
    a = ap.parse_args(argv)
    if a.sub == "search":
        report = atlas_bridge.search_report(
            " ".join(a.query),
            family=a.family,
            role=a.role,
            has_ffmpeg=True if a.ffmpeg else None,
            limit=a.limit,
        )
        report["techniques"] = [
            {
                "id": t["id"],
                "name": t["name"],
                "family": t["family"],
                "role": t.get("short_form_role"),
                "ffmpeg": bool(t.get("ffmpeg")),
                "inputs": effects.effect_input_mode(t),
                "has_web": bool(t.get("web_mechanism")),
                "kinetik_effect": t.get("kinetik_effect"),
                "has_risk_notes": bool(t.get("risk_notes")),
            }
            for t in report["techniques"]
        ]
        print(json.dumps(report, indent=1, ensure_ascii=False))
        return 0
    if a.sub == "show":
        name = " ".join(a.id)
        tech = effects.inspect_technique(name)
        if tech is None:
            near = atlas_bridge.close_names(name)
            hint = f"Close names: {', '.join(near)}. " if near else ""
            raise UserError(f"the atlas has no entry {name!r}. {hint}To look for one: eyecanndy atlas search WORDS")
        payload = {**tech, "inputs": effects.effect_input_mode(tech)}
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0
    print(json.dumps(atlas_bridge.shot_plan(" ".join(a.brief)), indent=1, ensure_ascii=False))
    return 0


def _frame_size(raw: str) -> tuple[int, int]:
    m = re.fullmatch(r"\s*(\d{1,5})\s*[xX]\s*(\d{1,5})\s*", raw)
    if not m:
        raise UserError(f"--size must be WIDTHxHEIGHT, for example 1080x1920, not {raw}")
    w, h = int(m[1]), int(m[2])
    if min(w, h) < 128 or w % 2 or h % 2:
        raise UserError(f"both sides of --size must be even numbers and at least 128, not {raw}")
    return w, h


def _cmd_plan(argv: list[str]) -> int:
    presets = ", ".join(sorted(autoplan.FORMATS))
    ap = argparse.ArgumentParser(prog="eyecanndy plan", description="Plan the graphics of a clip from the times of its words and write the plan as JSON.")
    ap.add_argument("words", type=Path, metavar="WORDS.json", help='a list of words, each with "w" (text), "t0" (start) and "t1" (end) in seconds; an empty list for a clip without speech')
    ap.add_argument("out", type=Path, metavar="PLAN.json", help="file to write the plan to")
    ap.add_argument("--format", choices=sorted(autoplan.FORMATS), metavar="PRESET", help=f"preset, one of: {presets} (default: the one in the brief, otherwise story)")
    ap.add_argument("--size", metavar="WxH", help="frame size (default 1920x1080 for podcast_16x9, 1080x1920 for every other preset)")
    ap.add_argument("--fps", type=float, default=30.0, metavar="N", help="frames per second, 1 to 120 (default 30)")
    ap.add_argument("--duration", type=float, required=True, metavar="SECONDS", help="length of the clip; no word may end after it")
    ap.add_argument("--yon", type=Path, metavar="BRIEF.md", help='brief with lines such as "Headline: ..." or "Price: ..."')
    a = ap.parse_args(argv)
    if not 1 <= a.fps <= 120:
        raise UserError(f"--fps must be a number from 1 to 120, not {a.fps:g}")
    if not math.isfinite(a.duration) or a.duration * a.fps < 2:
        raise UserError("--duration must be the length of the clip in seconds, for example 12.5")
    if a.out.is_dir():
        raise UserError(f"the plan is written to a file, and this is a folder: {a.out}")
    if a.out.resolve() in {p.resolve() for p in (a.words, a.yon) if p}:
        raise UserError(f"the plan would overwrite your file {a.out}. Give it another name")
    words = autocut.read_words(a.words, a.duration)
    direction = atlas_bridge.parse_direction(a.yon) if a.yon else {}
    fmt = a.format or direction.get("format") or "story"
    w, h = _frame_size(a.size) if a.size else autoplan.FORMATS[fmt].get("default_size", (1080, 1920))
    # Nobody has seen the picture yet, so a speaker in the middle is assumed.
    top, chin = round(0.18 * h), round(0.42 * h)
    person = {"head_top": top, "bottom": round(0.95 * h), "cx": round(0.5 * w), "face_rows": [round(0.20 * h), chin], "probe": round(0.28 * h), "head_w": round(0.75 * (chin - top))}
    prof = json.loads((Path(autoedit.__file__).resolve().parent / "styles" / "profile.json").read_text(encoding="utf-8"))
    n_frames = round(a.duration * a.fps)
    plan = autoplan.make_plan(words, n_frames, a.fps, (w, h), person, prof, direction=direction, explicit={"format": fmt})
    late = [f"{r['id']} comes {r['offset_ms']} ms away from its word" for r in core.sync_table(plan["elements"], words, a.fps) if not r["ok"]]
    if problems := core.validate_plan(plan, n_frames, len(words)) + late:
        raise UserError(f"no usable plan came out of these words, so nothing was written: {'; '.join(problems[:3])}")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(plan, indent=1, ensure_ascii=False), encoding="utf-8")
    unread = [f"This line of the brief was not understood and is not used: {line}" for line in direction.get("unread", [])]
    for note in unread + plan.get("warnings", []):
        print(f"note: {note}", file=sys.stderr)
    print(a.out)
    return 0


def _cmd_stills(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy stills", description="Draw single frames of a plan, as the finished video would show them.")
    ap.add_argument("work", type=Path, help="folder with the prepared clip, for example OUT/work from autoedit")
    ap.add_argument("plan", type=Path, help="plan to draw, for example OUT/plan_r0.json")
    ap.add_argument("out", type=Path, help="folder for the pictures, or a .png file for a single time")
    ap.add_argument("--times", default="0.2", help="seconds in the clip, separated by commas (default: 0.2)")
    a = ap.parse_args(argv)
    try:
        ts = [float(x) for x in a.times.split(",") if x.strip()]
    except ValueError:
        raise UserError(f"--times takes seconds separated by commas, for example 0.5,1.2, not {a.times}") from None
    notes: list[str] = []
    if len(ts) == 1:
        print(still.still(a.work, a.plan, ts[0], a.out, notes))
    else:
        written = still.still_batch(a.work, a.plan, ts, a.out, notes=notes)
        print(json.dumps([str(p) for p in written]))
    for note in notes:
        print(f"note: {note}", file=sys.stderr)
    return 0


class Command(NamedTuple):
    run: Callable[[list[str]], int]
    help: str


COMMANDS: dict[str, Command] = {
    "qc": Command(qc.main, "check a finished video: loudness, black or frozen parts, flashing"),
    "flash-scan": Command(flash_screen.main, "run only the flashing check on a video"),
    "atlas": Command(_cmd_atlas, "search and read the 227 film techniques, or plan shots from a sentence"),
    "effect": Command(effects.main, "apply one of 83 ready effects to a clip"),
    "realtor": Command(realtor.main, "join room clips into a property tour"),
    "autoedit": Command(autoedit.main, "cut and caption a clip, or add graphics to B-roll"),
    "autocut": Command(autocut.main, "remove pauses and false starts with word timings"),
    "inbox": Command(inbox.main, "run autoedit on every new recording in a folder"),
    "plan": Command(_cmd_plan, "write the motion plan for word timings"),
    "stills": Command(_cmd_stills, "draw single frames of a plan"),
    "build": Command(build.main, "render a plan to a video and check it"),
    "review": Command(review.main, "make a review page, or apply review notes"),
    "resolve": Command(resolve_handoff.main, "export the layers for DaVinci Resolve"),
    "studio": Command(studio.main, "open the preset library, or run saved choices"),
    "compare": Command(parity.main, "compare two renders frame by frame"),
    "analyze": Command(rea_bridge.main, "turn a video breakdown into a plan (needs the separate rea-video program)"),
    "skills": Command(skills_cli.main, "install the three agent skills"),
    "doctor": Command(lambda rest: station.main(["doctor", *rest]), "show what is installed and what is missing"),
    "fetch-faces": Command(lambda rest: faces.main(["fetch", *rest]), "download the face finder model"),
}


def _usage() -> str:
    width = max(map(len, COMMANDS)) + 2
    rows = "\n".join(f"  {name:<{width}}{c.help}" for name, c in COMMANDS.items())
    return (
        f"Eyecanndy Studio {__version__}\n\nUsage: eyecanndy COMMAND [options]\n\n{rows}\n\n"
        "Options of one command: eyecanndy COMMAND --help\n"
        "Exit codes: 0 done, 1 a check failed, 2 could not run (the message says why)."
    )


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(_usage())
        return 0
    if args[0] in ("-V", "--version"):
        print(f"eyecanndy {__version__}")
        return 0
    name, rest = args[0], args[1:]
    if name not in COMMANDS:
        near = difflib.get_close_matches(name, COMMANDS, n=1)
        hint = f"Did you mean {near[0]}? " if near else ""
        print(f"Unknown command: {name}. {hint}Available: {', '.join(sorted(COMMANDS))}", file=sys.stderr)
        return 2
    try:
        return COMMANDS[name].run(rest)
    except UserError as exc:
        print(f"eyecanndy {name}: {exc}", file=sys.stderr)
    except BrokenPipeError:  # the reader stopped early, for example `| head`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except KeyboardInterrupt:
        print(f"eyecanndy {name}: stopped", file=sys.stderr)
        return 130
    except Exception as exc:
        if os.environ.get("EYECANNDY_DEBUG"):
            raise
        print(f"eyecanndy {name}: {type(exc).__name__}: {exc} (set EYECANNDY_DEBUG=1 for the full trace)", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
