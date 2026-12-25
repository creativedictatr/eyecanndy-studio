"""Real-estate property tour builder (`emlakçı editi`): normalize, stitch B-roll clips, and invoke realtor_3d."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Any

from eyecanndy import atlas_bridge, autoedit, build, core, media, preflight, qc
from eyecanndy import music as music_mod
from eyecanndy.errors import UserError

VALID_TRANSITIONS = {"whip": "slideleft", "wipe": "wipeleft", "fade": "fade", "cut": None}
VIDEO_FILES = (".mp4", ".mov", ".m4v", ".mkv")
MIN_CLIP_S = 0.4
# What a listing says on the screen. Only the version with graphics draws it.
TEXT_FIELDS = ("headline", "price", "area", "rooms", "location", "floor", "features", "cards", "callouts", "cta", "agent", "phone")
LISTING = """# Property listing. English and Turkish keys work, for example Price or Fiyat.
# Remove the "#" in front of a key and write your own facts. Use only facts you have checked.
# The text is drawn in the version with graphics: eyecanndy realtor assemble ... --yon listing.md --studio-out FOLDER
Format: realtor_3d
# Between the rooms: whip, wipe, fade or cut
Transition: whip
# Headline: Sea-View Terrace Residence
# The cards hold four facts, taken in this order: Price, Area, Rooms, Location, Floor, Features.
# Price: $420,000
# Area: 145 m²
# Rooms: 3+1
# Location: Urla
# Floor: Garden Duplex
# Features: Smart Home, Private Terrace, Parking
# Room names with the second they appear. Without this line the names of the clip files are used.
# Callouts: 0.3=Exterior, 2.5=Living Room, 5.0=Kitchen, 7.5=Terrace
# The contact line closes a tour of at least 2.2 seconds.
# CTA: Book Private Viewing
# Agent: Studio Advisors
# Phone: +90 555 000 0000
# synth, none, or an audio file next to this listing
# Music: synth
"""


class RealtorError(UserError):
    """A tour cannot be made from what was given."""


def _local(raw: str | Path, label: str) -> Path:
    text = str(raw).strip()
    if not text:
        raise RealtorError(f"the path of the {label} is empty")
    if media.is_url(text):
        raise RealtorError(f"the {label} must be a local file, not a web address: {text}")
    return Path(text)


def _derive_room_label(clip_path: Path) -> str:
    stem = re.sub(r"^[0-9]+[-_.\s]*", "", clip_path.stem)
    words = re.sub(r"[-_,;|=]+", " ", stem).split()  # the last four separate the entries of a Callouts line
    return " ".join(w.capitalize() for w in words)[:36] or "Space"


def init_listing(out_path: str | Path, *, force: bool = False) -> Path:
    """Write a clean bilingual EN/TR property brief (`listing.md`) template."""
    out = _local(out_path, "listing")
    if out.is_dir():
        raise RealtorError(f"this is a folder, not a listing file: {out}")
    autoedit.make_folder(out.parent)
    try:
        if not force:
            with out.open("x", encoding="utf-8") as fh:
                fh.write(LISTING)
            return out
        fd, tmp = tempfile.mkstemp(prefix=f".tmp_{out.name}_", dir=str(out.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(LISTING)
            Path(tmp).replace(out)
        finally:
            Path(tmp).unlink(missing_ok=True)
    except FileExistsError as exc:
        raise RealtorError(f"listing file already exists: {out}. Pass --force to overwrite it") from exc
    except OSError as exc:
        raise RealtorError(f"cannot write the listing {out}: {exc.strerror}") from exc
    return out


def _rate(fps: float) -> Fraction:
    """29.97 means 30000/1001, the rate cameras write."""
    return next((r for r in media.STANDARD_RATES if abs(float(r) - fps) < 0.005), Fraction(fps).limit_denominator(1001))


def _write_brief(listing: str, direction: dict, timeline: list[dict[str, Any]], dst: Path) -> Path:
    """The listing plus what the clips tell: the preset, and room names with their times."""
    lines = [listing.rstrip()] if listing.strip() else []
    if "format" not in direction:
        lines.append("Format: realtor_3d")
    if "callouts" not in direction:
        lines.append("Callouts: " + ", ".join(f"{row['t_in']}={row['label']}" for row in timeline))
    dst.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return dst


def _encode(inputs: list[Path], graph: str, dst: Path, what: str, *, frames: int | None = None) -> None:
    media.run_ok(
        [
            "ffmpeg", "-v", "error", "-y", *(x for p in inputs for x in ("-i", media.arg(p))),
            "-filter_complex", f"{graph},{media.BT709}[v]", "-map", "[v]", *(["-frames:v", str(frames)] if frames else []),
            "-c:v", "libx264", "-crf", "15", "-preset", "medium", *media.H264_COMPAT, "-an", dst,
        ],
        what,
    )


def _stitch(clips: list[Path], counts: list[int], rate: Fraction, xfade: str | None, overlap: int, dst: Path) -> None:
    if xfade is None:
        _encode(clips, "".join(f"[{k}:v]" for k in range(len(clips))) + f"concat=n={len(clips)}:v=1:a=0", dst, "Joining the clips")
        return
    parts, prev, start = [], "[0:v]", 0
    for k in range(1, len(clips)):
        start += counts[k - 1] - overlap
        parts.append(f"{prev}[{k}:v]xfade=transition={xfade}:duration={float(overlap / rate):.6f}:offset={float(start / rate):.6f}")
        prev = f"[x{k}]"
    _encode(clips, "".join(f"{part}[x{k}];" for k, part in enumerate(parts[:-1], start=1)) + parts[-1], dst, "Joining the clips")


def _music_bed(src: str, cuts: list[float], seconds: float, dst: Path) -> None:
    if src == "synth":
        grid = music_mod.fit_grid(cuts, seconds)
        music_mod.write_wav(dst, music_mod.synth_bed(seconds + 0.1, grid["bpm"], grid["phase"]))
        return
    media.run_ok(
        ["ffmpeg", "-v", "error", "-y", "-stream_loop", "-1", "-i", media.arg(src), "-map", "0:a:0", "-t", f"{seconds + 0.1:.3f}", "-ac", "2", "-ar", "48000", dst],
        f"Reading the music track {Path(src).name}",
    )


def _write_tour(video: Path, bed: Path | None, seconds: float, out: Path) -> None:
    """Write next to the target and move it there, so a run that fails leaves an older tour as it was."""
    part = out.with_name(f".{out.stem}.part{out.suffix}")
    sound: list[str | Path] = []
    if bed:
        level, _, _ = build.normalize(["-i", str(bed)], "[1:a]anull", seconds)
        sound = ["-i", bed, "-filter_complex", f"[1:a]{level}[a]", "-map", "0:v", "-map", "[a]", "-c:a", "aac", "-aac_coder", "fast", "-b:a", "192k", "-ar", "48000", "-shortest"]
    try:
        media.run_ok(["ffmpeg", "-v", "error", "-y", "-i", video, *sound, "-c:v", "copy", "-movflags", "+faststart", part], f"Writing {out.name}")
        part.replace(out)
    except OSError as exc:
        raise RealtorError(f"cannot write {out}: {exc.strerror}") from exc
    finally:
        part.unlink(missing_ok=True)


def assemble_tour(
    clips: list[str | Path],
    out_video: str | Path,
    *,
    size: str = "1080x1920",
    fps: float = 30.0,
    clip_dur: float | None = 2.5,
    transition: str | None = None,
    trans_dur: float = 0.3,
    music: str | None = None,
    yon: str | Path | None = None,
    studio_out: str | Path | None = None,
    stills_only: bool = True,
    run_qc: bool = False,
    allow_silent: bool = False,
) -> dict[str, Any]:
    """Normalize and stitch multi-room B-roll clips into a tour video and optional Studio edit.

    `transition` and `music` are explicit choices and win over the listing (`yon`).
    """
    if not clips:
        raise RealtorError("at least one input clip is required")
    w, h = autoedit.parse_size(size)
    if isinstance(fps, bool) or not isinstance(fps, (int, float)) or not math.isfinite(fps) or not (1.0 <= fps <= 120.0):
        raise RealtorError(f"--fps must be between 1 and 120, got {fps!r}")
    if clip_dur is not None and (isinstance(clip_dur, bool) or not math.isfinite(clip_dur) or clip_dur < 0.5):
        raise RealtorError(f"--clip-dur must be at least 0.5 seconds, or 0 for whole clips, got {clip_dur!r}")
    if isinstance(trans_dur, bool) or not math.isfinite(trans_dur) or not (0.1 <= trans_dur <= 1.0):
        raise RealtorError(f"--trans-dur must be between 0.1 and 1 second, got {trans_dur!r}")
    media.require("ffmpeg", "ffprobe")

    out_p = _local(out_video, "output video").resolve()
    if out_p.suffix.lower() not in VIDEO_FILES or out_p.is_dir():
        raise RealtorError(f"--out must name a video file that ends in {', '.join(VIDEO_FILES)}, got {out_p.name}")
    manifest_path = out_p.with_name(f"{out_p.stem}_manifest.json")
    clip_paths = [_local(raw, "clip") for raw in clips]
    infos = [media.probe(cp) for cp in clip_paths]
    for info in infos:
        if (info.duration_s or 0.0) < MIN_CLIP_S:
            raise RealtorError(f"this clip is shorter than {MIN_CLIP_S} s: {info.path}")

    yon_p = _local(yon, "listing") if yon is not None else None
    listing = autoedit.read_brief(yon_p) if yon_p else ""
    direction = atlas_bridge.parse_direction(listing) if yon_p else {}
    warnings = [w for info in infos for w in autoedit.hdr_warning(info)] + autoedit.unread_lines(direction)

    wanted = core.fold_key(transition.strip()) if transition else direction.get("transition") or "whip"
    wanted = "cut" if wanted == "none" else wanted
    if transition and wanted not in VALID_TRANSITIONS:
        raise RealtorError(f"--transition must be one of {', '.join(sorted(VALID_TRANSITIONS))}, got {transition!r}")
    # The clips slide, wipe or fade into each other here. The graphics step adds the blur of a whip, and what only it can draw.
    in_tour = wanted if wanted in VALID_TRANSITIONS else "cut"
    in_graphics = wanted if wanted == "whip" or wanted not in VALID_TRANSITIONS else "none"
    if in_tour != wanted and studio_out is None and len(infos) > 1:
        warnings.append(f"The transition {wanted} is drawn only in the version with graphics, so {out_p.name} has hard cuts. Add --studio-out FOLDER, or choose whip, wipe, fade or cut.")

    if music is not None or not yon_p:
        track = music_mod.measure(music_mod.resolve(music))
    else:
        track = music_mod.measure(music_mod.resolve(direction.get("music"), yon_p.resolve().parent, Path.cwd()))
    music_chosen = music is not None or "music" in direction
    warnings += music_mod.quiet_warning(track)
    if not track and (with_sound := [info.path.name for info in infos if info.has_audio]):
        warnings.append(f"A tour does not use the sound of the clips ({', '.join(with_sound[:5])}{' and more' if len(with_sound) > 5 else ''}), so {out_p.name} is silent. For music pass --music synth or --music FILE.")

    inputs = {"clip": clip_paths, "music track": [Path(track["src"])] if track and track["src"] != "synth" else [], "listing": [yon_p] if yon_p else []}
    for what, files in inputs.items():
        for f in files:
            if any(qc._same_file_target(f, made) for made in (out_p, manifest_path)):
                raise RealtorError(f"--out would overwrite the {what} {f}. Choose another name.")

    studio_dir = _local(studio_out, "output folder").resolve() if studio_out is not None else None
    if studio_dir is not None:
        preflight.require_renderer()
        if not stills_only:
            autoedit.approved(studio_dir)
        if yon_p and yon_p.resolve() == studio_dir / "yon_resolved.md":
            raise RealtorError(f"{yon_p} is written by this command and would lose your text. Give the listing another name.")
        autoedit.claim_folder(studio_dir, out_p, *clip_paths, *inputs["music track"])
    elif not_drawn := [k for k in TEXT_FIELDS if direction.get(k)]:
        warnings.append(f"The text of {yon_p.name} is not in {out_p.name} ({', '.join(not_drawn)}). Add --studio-out FOLDER to make the version with graphics.")

    rate = _rate(fps)
    counts = [max(1, int(min(info.duration_s, clip_dur or math.inf) * rate + 1e-6)) for info in infos]
    xfade = VALID_TRANSITIONS[in_tour] if len(infos) > 1 else None
    overlap = max(1, min(round(trans_dur * rate), int(min(counts) * 0.4))) if xfade else 0

    timeline: list[dict[str, Any]] = []
    start = 0
    for idx, (cp, count) in enumerate(zip(clip_paths, counts, strict=True)):
        timeline.append(
            {
                "index": idx,
                "file": cp.name,
                "label": _derive_room_label(cp),
                "t_in": round(float(start / rate), 3),
                "t_out": round(float((start + count) / rate), 3),
                "clip_duration_s": round(float(count / rate), 3),
            }
        )
        start += count - overlap
    total_dur = timeline[-1]["t_out"]
    cuts = [row["t_in"] for row in timeline[1:]]

    autoedit.make_folder(out_p.parent)
    with tempfile.TemporaryDirectory(prefix="eyecanndy_realtor_") as tmp_s:
        tmp = Path(tmp_s)
        parts: list[Path] = []
        for idx, (info, count) in enumerate(zip(infos, counts, strict=True)):
            # tpad holds the last picture when a clip has fewer pictures than its length promises.
            fit = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,setpts=PTS-STARTPTS,fps={rate},tpad=stop_mode=clone:stop=-1"
            parts.append(tmp / f"part_{idx:03d}.mp4")
            _encode([info.path], f"[0:V:0]{autoedit.picture_filter(info)},{fit}", parts[-1], f"Reading {info.path.name}", frames=count)
        joined = parts[0]
        if len(parts) > 1:
            joined = tmp / "joined.mp4"
            _stitch(parts, counts, rate, xfade, overlap, joined)
        bed = None
        if track:
            bed = tmp / "bed.wav"
            _music_bed(track["src"], cuts, total_dur, bed)
        _write_tour(joined, bed, total_dur, out_p)

    manifest: dict[str, Any] = {
        "status": "ASSEMBLED",
        "out_video": out_p.name,
        "size": [w, h],
        "fps": fps,
        "duration_s": total_dur,
        "transition": in_tour,
        "transition_duration_s": round(float(overlap / rate), 3),
        "music": Path(track["src"]).name if track else ("none" if music_chosen else None),
        "timeline": timeline,
    }

    studio_failed = False
    target_for_qc = out_p
    if studio_dir is not None:
        if not music_chosen:
            warnings.append("No music was chosen, so the version with graphics gets the built-in music. To decide yourself pass --music synth, none or FILE.")
        studio_res = autoedit.run(
            out_p,
            studio_dir,
            0.0,
            None,
            f"{w}x{h}",
            Path(autoedit.__file__).resolve().parent / "styles" / "profile.json",
            3,
            direction.get("format") or "realtor_3d",
            None,
            "none" if music_chosen else "synth",  # chosen music is in the tour already
            in_graphics,
            _write_brief(listing, direction, timeline, studio_dir / "yon_resolved.md"),
            stills_only=stills_only,
            broll=True,
            cuts_override=[round(c + float(overlap / rate) / 2, 4) for c in cuts],
            allow_silent=allow_silent,
        )
        studio_out_path = Path(studio_res["output"]) if studio_res.get("output") else None
        studio_status = studio_res.get("status")
        studio_ok = (
            studio_status == "STILLS_READY"
            if stills_only
            else (studio_status in autoedit.VERIFIED and studio_out_path is not None and studio_out_path.is_file())
        )
        manifest["studio"] = {
            "status": studio_status,
            **({"plan_errors": studio_res["plan_errors"]} if studio_res.get("plan_errors") else {}),
            "output": studio_out_path.name if studio_out_path else None,
            "rounds": studio_res.get("rounds"),
            "warnings": studio_res.get("warnings"),
            **({"approval": "approval.html"} if stills_only else {}),
        }
        warnings += studio_res.get("warnings") or []
        if studio_ok:
            manifest["status"] = str(studio_status)
            if studio_out_path:
                target_for_qc = studio_out_path
        else:
            studio_failed = True
            missing = studio_status in (*autoedit.VERIFIED, "STILLS_READY")
            manifest["status"] = "STUDIO_OUTPUT_MISSING" if missing else str(studio_status or "STUDIO_FAILED")

    manifest["warnings"] = list(dict.fromkeys(warnings))
    if studio_failed:
        manifest["exit_code"] = 1
    elif run_qc:
        manifest["qc"] = qc.audit_video(target_for_qc, allow_silent=allow_silent)
        manifest["exit_code"] = int(manifest["qc"]["exit_code"])
    else:
        manifest["exit_code"] = 0

    manifest["manifest"] = manifest_path.name
    try:
        manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError as exc:
        raise RealtorError(f"cannot write {manifest_path}: {exc.strerror}") from exc
    # Which file was really used is shown here; the manifest may be handed on and holds no private paths.
    return manifest | ({"music_path": track["src"]} if track and track["src"] != "synth" else {})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy realtor", description="Join room clips into a property tour and draw the facts of a listing on it.")
    sub = ap.add_subparsers(dest="sub", required=True)

    ini = sub.add_parser("init", help="write an empty listing to fill in (English and Turkish keys)")
    ini.add_argument("out", type=Path, help="the listing file to write, for example listing.md")
    ini.add_argument("--force", action="store_true", help="overwrite an existing file")

    asm = sub.add_parser("assemble", help="join clips into one tour, and with --studio-out draw the listing on it")
    asm.add_argument("clips", nargs="+", type=Path, help="the clips in the order of the tour; their file names become room names")
    asm.add_argument("--out", required=True, type=Path, help="the tour to write (.mp4, .mov, .m4v or .mkv); NAME_manifest.json is written next to it")
    asm.add_argument("--size", default="1080x1920", help="WIDTHxHEIGHT; clips are scaled to fill it and cropped at the centre (default 1080x1920)")
    asm.add_argument("--fps", type=float, default=30.0, help="pictures per second, 1 to 120 (default 30)")
    asm.add_argument("--clip-dur", type=float, default=2.5, help="use at most this many seconds of each clip, 0 for whole clips (default 2.5)")
    asm.add_argument("--transition", choices=sorted(VALID_TRANSITIONS), help="between the clips; without it the listing decides, then whip")
    asm.add_argument("--trans-dur", type=float, default=0.3, help="length of a transition in seconds, 0.1 to 1; shorter for short clips (default 0.3)")
    asm.add_argument("--music", help="'synth', 'none' or an audio file; without it the listing decides")
    asm.add_argument("--yon", type=Path, metavar="LISTING", help="listing with the facts, the transition and the music (listing.md)")
    asm.add_argument("--studio-out", type=Path, metavar="FOLDER", help="also make the version with graphics in this folder: first pictures and an approval page")
    asm.add_argument("--full", action="store_true", help="with --studio-out: render the video with graphics, not only the pictures")
    asm.add_argument("--qc", action="store_true", help="check the finished video: size, sound level, flashing, black pictures")
    asm.add_argument("--allow-silent", action="store_true", help="accept a video without any sound in the checks")

    try:
        args = ap.parse_args(argv)
        if args.sub == "assemble" and args.full and args.studio_out is None:
            asm.error("--full needs --studio-out FOLDER")
    except SystemExit as exc:
        return 2 if exc.code else 0

    if args.sub == "init":
        try:
            p = init_listing(args.out, force=args.force)
        except UserError as exc:
            print(json.dumps({"status": "ERROR", "exit_code": 2, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 2
        print(p)
        return 0

    try:
        res = assemble_tour(
            args.clips,
            args.out,
            size=args.size,
            fps=args.fps,
            clip_dur=args.clip_dur or None,
            transition=args.transition,
            trans_dur=args.trans_dur,
            music=args.music,
            yon=args.yon,
            studio_out=args.studio_out,
            stills_only=not args.full,
            run_qc=args.qc,
            allow_silent=args.allow_silent,
        )
    except UserError as exc:
        print(json.dumps({"status": "ERROR", "exit_code": 2, "error": str(exc)}, ensure_ascii=False))
        return 2

    for warning in res["warnings"]:
        print(f"eyecanndy realtor: {warning}", file=sys.stderr)
    print(json.dumps(res, indent=2, ensure_ascii=False, allow_nan=False))
    return int(res["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
