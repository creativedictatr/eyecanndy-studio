"""Unified CLI for Eyecanndy Studio (`eyecanndy <subcommand>` / `python3 -m eyecanndy`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from eyecanndy import (
    atlas_bridge,
    autocut,
    autoedit,
    autoplan,
    build,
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


def _cmd_atlas(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy atlas", description="Search, inspect, or plan with the 227-entry film atlas.")
    sub = ap.add_subparsers(dest="sub", required=True)
    s = sub.add_parser("search")
    s.add_argument("query", nargs="?", default=None)
    s.add_argument("--family")
    s.add_argument("--role")
    s.add_argument("--ffmpeg", action="store_true")
    s.add_argument("--limit", type=int, default=20)
    sh = sub.add_parser("show")
    sh.add_argument("id")
    p = sub.add_parser("plan")
    p.add_argument("brief")
    a = ap.parse_args(argv)
    if a.sub == "search":
        hits = atlas_bridge.search(
            a.query,
            family=a.family,
            role=a.role,
            has_ffmpeg=True if a.ffmpeg else None,
            limit=a.limit,
        )
        rows = [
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
            for t in hits
        ]
        print(json.dumps({"count": len(rows), "techniques": rows}, indent=1, ensure_ascii=False))
        return 0
    if a.sub == "show":
        tech = effects.inspect_technique(a.id)
        if tech is None:
            print(json.dumps({"error": f"technique not found: {a.id}"}, ensure_ascii=False), file=sys.stderr)
            return 2
        payload = {**tech, "inputs": effects.effect_input_mode(tech)}
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0
    print(json.dumps(atlas_bridge.shot_plan(a.brief), indent=1, ensure_ascii=False))
    return 0


def _cmd_plan(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy plan", description="Build a deterministic motion plan JSON.")
    ap.add_argument("words", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--format", default="story", choices=sorted(autoplan.FORMATS))
    ap.add_argument("--size", default=None)
    ap.add_argument("--fps", type=float, default=30.0)
    ap.add_argument("--duration", type=float, required=True)
    ap.add_argument("--yon", type=Path)
    a = ap.parse_args(argv)
    words = json.loads(a.words.read_text(encoding="utf-8"))
    size_str = a.size or ("1920x1080" if a.format == "podcast_16x9" else "1080x1920")
    w, h = map(int, size_str.split("x"))
    person = {"head_top": round(0.18 * h), "bottom": round(0.95 * h), "cx": round(0.5 * w), "face_rows": [round(0.20 * h), round(0.42 * h)], "probe": round(0.28 * h)}
    prof_path = Path(autoedit.__file__).resolve().parent / "styles" / "profile.json"
    prof = json.loads(prof_path.read_text(encoding="utf-8"))
    prof["format"] = a.format
    direction = atlas_bridge.parse_direction(a.yon) if a.yon else None
    plan = autoplan.make_plan(words, round(a.duration * a.fps), a.fps, (w, h), person, prof, direction=direction)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(plan, indent=1, ensure_ascii=False), encoding="utf-8")
    print(a.out)
    return 0


def _cmd_stills(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy stills", description="Render one or more key still frames.")
    ap.add_argument("work", type=Path)
    ap.add_argument("plan", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--times", default="0.2", help="comma-separated seconds (renders contact batch if >1)")
    a = ap.parse_args(argv)
    ts = [float(x) for x in a.times.split(",") if x.strip()]
    if len(ts) == 1:
        print(still.still(a.work, a.plan, ts[0], a.out))
    else:
        written = still.still_batch(a.work, a.plan, ts, a.out)
        print(json.dumps([str(p) for p in written]))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    commands = {
        "analyze": rea_bridge.main,
        "doctor": lambda rest: station.main(["doctor", *rest]),
        "atlas": _cmd_atlas,
        "compare": parity.main,
        "effect": effects.main,
        "studio": studio.main,
        "autoedit": autoedit.main,
        "autocut": autocut.main,
        "plan": _cmd_plan,
        "qc": qc.main,
        "realtor": realtor.main,
        "stills": _cmd_stills,
        "build": build.main,
        "review": review.main,
        "inbox": inbox.main,
        "resolve": resolve_handoff.main,
        "skills": skills_cli.main,
        "flash-scan": flash_screen.main,
        "fetch-faces": lambda rest: faces.main(["fetch", *rest]),
    }
    if not args or args[0] in ("-h", "--help"):
        print("Eyecanndy Studio CLI\n\nSubcommands:")
        for k in sorted(commands):
            print(f"  {k}")
        return 0
    cmd, rest = args[0], args[1:]
    if cmd not in commands:
        print(f"Unknown command: {cmd}. Available: {', '.join(sorted(commands))}", file=sys.stderr)
        return 2
    return commands[cmd](rest)


if __name__ == "__main__":
    raise SystemExit(main())
