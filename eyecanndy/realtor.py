"""Real-estate property tour builder (`emlakçı editi`): normalize, stitch B-roll clips, and invoke realtor_3d."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from eyecanndy import atlas_bridge, autoedit, build, qc
from eyecanndy import music as music_mod

VALID_TRANSITIONS = {"whip": "slideleft", "wipe": "wipeleft", "fade": "fade", "cut": None}
URL_PREFIX_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")


class RealtorError(ValueError):
    """Validation or rendering error in real-estate tour assembly."""


def _reject_url(raw: str | Path, label: str) -> Path:
    text = str(raw).strip()
    if not text:
        raise RealtorError(f"{label} path cannot be empty")
    if URL_PREFIX_RE.match(text) or "://" in text:
        raise RealtorError(f"{label} URLs are not permitted: {text}")
    return Path(text)


def _derive_room_label(clip_path: Path) -> str:
    stem = re.sub(r"^[0-9]+[-_.\s]*", "", clip_path.stem)
    words = re.sub(r"[-_]+", " ", stem).strip()
    if not words:
        return "Space"
    return " ".join(w.capitalize() for w in words.split())[:36]


def init_listing(out_path: str | Path, *, force: bool = False) -> Path:
    """Write a clean bilingual EN/TR property brief (`listing.md`) template."""
    out = _reject_url(out_path, "listing output")
    template = """# Property Listing Brief (EN / TR supported keys)
# Uncomment and replace ONLY verified property details before rendering.
# Omitted fields fall back to neutral overview labels instead of sample values.
Format: realtor_3d
Transition: whip
# Headline: Sea-View Terrace Residence
# Price: $420,000
# Area: 145 m²
# Rooms: 3+1
# Location: Urla
# Floor: Garden Duplex
# Features: Smart Home, Private Terrace, Parking
# Callouts: 0.3=Exterior, 2.5=Living Room, 5.0=Kitchen, 7.5=Terrace
# CTA: Book Private Viewing
# Agent: Studio Advisors
# Phone: +90 555 000 0000
# Music: synth
"""
    out.parent.mkdir(parents=True, exist_ok=True)
    if not force:
        try:
            with out.open("x", encoding="utf-8") as fh:
                fh.write(template)
        except (FileExistsError, IsADirectoryError) as exc:
            raise RealtorError(f"listing file already exists: {out.name}; pass --force to overwrite") from exc
        return out

    if out.exists() and not out.is_symlink() and out.is_dir():
        raise RealtorError(f"listing path is a directory: {out.name}")
    fd, tmp_s = tempfile.mkstemp(prefix=f".tmp_{out.name}_", dir=str(out.parent))
    tmp_p = Path(tmp_s)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(template)
        tmp_p.replace(out)
    except Exception:
        tmp_p.unlink(missing_ok=True)
        raise
    return out


def _parse_size(size: str) -> tuple[int, int]:
    m = re.match(r"^\s*(\d+)x(\d+)\s*$", size)
    if not m:
        raise RealtorError(f"size must be WxH, got {size!r}")
    w, h = int(m.group(1)), int(m.group(2))
    if w < 128 or h < 128 or w % 2 or h % 2:
        raise RealtorError(f"size dimensions must be even integers >= 128, got {size!r}")
    return w, h


def _run_ffmpeg(argv: list[str]) -> None:
    proc = subprocess.run(argv, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or f"ffmpeg exited {proc.returncode}").strip()
        raise RealtorError(msg[-1200:])


def _merge_direction(yon: Path | None, timeline: list[dict[str, Any]], music_val: str | None, dst: Path, *, strip_music: bool = False) -> Path:
    lines: list[str] = []
    parsed: dict[str, Any] = {}
    if yon is not None:
        raw_text = yon.read_text(encoding="utf-8")
        parsed = atlas_bridge.parse_direction(raw_text)
        for ln in raw_text.rstrip().splitlines():
            if strip_music and re.match(r"^\s*[-*]?\s*(music|muzik|müzik)\s*:", ln, re.IGNORECASE):
                continue
            lines.append(ln)
    if "format" not in parsed:
        lines.append("Format: realtor_3d")
    if "callouts" not in parsed and timeline:
        spec = ", ".join(f"{row['t_in']}={row['label']}" for row in timeline)
        lines.append(f"Callouts: {spec}")
    if not strip_music and "music" not in parsed and music_val:
        lines.append(f"Music: {music_val}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return dst


def assemble_tour(
    clips: list[str | Path],
    out_video: str | Path,
    *,
    size: str = "1080x1920",
    fps: float = 30.0,
    clip_dur: float | None = 2.5,
    transition: str = "whip",
    trans_dur: float = 0.3,
    music: str | None = None,
    yon: str | Path | None = None,
    studio_out: str | Path | None = None,
    stills_only: bool = True,
    run_qc: bool = False,
    allow_silent: bool = False,
) -> dict[str, Any]:
    """Normalize and stitch multi-room B-roll clips into a tour video and optional Studio edit."""
    if not clips:
        raise RealtorError("at least one input clip is required")
    w, h = _parse_size(size)
    if isinstance(fps, bool) or not isinstance(fps, (int, float)) or not math.isfinite(fps) or not (1.0 <= fps <= 120.0):
        raise RealtorError(f"fps must be between 1 and 120, got {fps!r}")
    if clip_dur is not None and (isinstance(clip_dur, bool) or not math.isfinite(clip_dur) or clip_dur < 0.5):
        raise RealtorError(f"clip_dur must be >= 0.5s, got {clip_dur!r}")
    tr_key = atlas_bridge.core.fold_key(transition.strip())
    if tr_key not in VALID_TRANSITIONS:
        raise RealtorError(f"transition must be one of {sorted(VALID_TRANSITIONS)}, got {transition!r}")
    if isinstance(trans_dur, bool) or not math.isfinite(trans_dur) or not (0.1 <= trans_dur <= 1.0):
        raise RealtorError(f"trans_dur must be between 0.1 and 1.0s, got {trans_dur!r}")

    out_p = _reject_url(out_video, "output video").resolve()
    clip_paths: list[Path] = []
    clip_metas: list[dict[str, Any]] = []
    for idx, raw in enumerate(clips):
        cp = _reject_url(raw, f"clip[{idx}]")
        if not cp.is_file():
            raise RealtorError(f"clip[{idx}] not found: {cp}")
        if qc._same_file_target(cp, out_p):
            raise RealtorError(f"out_video must not overwrite input clip[{idx}]")
        meta = qc._probe_video(cp)
        if not meta or not meta.get("duration_s") or float(meta["duration_s"]) < 0.4:
            raise RealtorError(f"clip[{idx}] is unreadable or shorter than 0.4s: {cp.name}")
        clip_paths.append(cp.resolve())
        clip_metas.append(meta)

    yon_p: Path | None = None
    if yon is not None:
        yon_p = _reject_url(yon, "yon")
        if not yon_p.is_file():
            raise RealtorError(f"listing/direction file not found: {yon_p}")
        yon_p = yon_p.resolve()

    explicit_silent = music is not None and str(music).strip().lower() in ("", "none")
    yon_silent = (
        music is None
        and yon_p is not None
        and str(atlas_bridge.parse_direction(yon_p).get("music") or "").strip().lower() == "none"
    )
    music_mode: str | None = None
    music_file: Path | None = None
    if music is not None and not explicit_silent:
        m_str = str(music).strip()
        if m_str.lower() == "synth":
            music_mode = "synth"
        else:
            mp = _reject_url(m_str, "music")
            if not mp.is_file():
                raise RealtorError(f"music track not found: {mp}")
            music_mode = "file"
            music_file = mp.resolve()

    studio_dir = _reject_url(studio_out, "studio_out").resolve() if studio_out is not None else None

    eff_durs = [
        round(min(float(meta["duration_s"]), float(clip_dur)) if clip_dur is not None else float(meta["duration_s"]), 3)
        for meta in clip_metas
    ]
    xf_name = VALID_TRANSITIONS[tr_key]
    eff_trans = 0.0
    if len(clip_paths) > 1 and xf_name is not None:
        eff_trans = round(min(trans_dur, min(eff_durs) * 0.4), 3)
        eff_trans = max(0.1, eff_trans)

    out_p.parent.mkdir(parents=True, exist_ok=True)
    timeline: list[dict[str, Any]] = []
    cur_start = 0.0
    for idx, (cp, eff_d) in enumerate(zip(clip_paths, eff_durs, strict=True)):
        timeline.append(
            {
                "index": idx,
                "file": cp.name,
                "label": _derive_room_label(cp),
                "t_in": round(cur_start, 3),
                "t_out": round(cur_start + eff_d, 3),
                "clip_duration_s": eff_d,
            }
        )
        cur_start += eff_d - eff_trans if idx + 1 < len(clip_paths) else eff_d
    total_dur = round(sum(eff_durs) - max(0, len(clip_paths) - 1) * eff_trans, 3)

    with tempfile.TemporaryDirectory(prefix="eyecanndy_realtor_") as tmp_s:
        tmp = Path(tmp_s)
        norm_clips: list[Path] = []
        vf_norm = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={fps:g},setsar=1,format=yuv420p"
        for idx, (cp, eff_d) in enumerate(zip(clip_paths, eff_durs, strict=True)):
            dst = tmp / f"norm_{idx:03d}.mp4"
            _run_ffmpeg(
                [
                    "ffmpeg", "-v", "error", "-y", "-t", f"{eff_d:g}", "-i", str(cp),
                    "-vf", vf_norm, "-c:v", "libx264", "-crf", "15", "-preset", "medium", "-pix_fmt", "yuv420p", "-an",
                    str(dst),
                ]
            )
            norm_clips.append(dst)

        stitched_video = tmp / "stitched_video.mp4"
        if len(norm_clips) == 1:
            stitched_video = norm_clips[0]
        elif xf_name is None:
            cmd = ["ffmpeg", "-v", "error", "-y"]
            for nc in norm_clips:
                cmd.extend(["-i", str(nc)])
            refs = "".join(f"[{k}:v]" for k in range(len(norm_clips)))
            cmd.extend(
                [
                    "-filter_complex", f"{refs}concat=n={len(norm_clips)}:v=1:a=0[v]",
                    "-map", "[v]", "-c:v", "libx264", "-crf", "15", "-preset", "medium", "-pix_fmt", "yuv420p", "-an",
                    str(stitched_video),
                ]
            )
            _run_ffmpeg(cmd)
        else:
            cmd = ["ffmpeg", "-v", "error", "-y"]
            for nc in norm_clips:
                cmd.extend(["-i", str(nc)])
            parts: list[str] = []
            prev = "[0:v]"
            for k in range(1, len(norm_clips)):
                off = timeline[k]["t_in"]
                out_lbl = "[v]" if k == len(norm_clips) - 1 else f"[vx{k}]"
                parts.append(f"{prev}[{k}:v]xfade=transition={xf_name}:duration={eff_trans:g}:offset={off:g}{out_lbl}")
                prev = out_lbl
            _run_ffmpeg(
                [
                    *cmd,
                    "-filter_complex", ";".join(parts),
                    "-map", "[v]", "-c:v", "libx264", "-crf", "15", "-preset", "medium", "-pix_fmt", "yuv420p", "-an",
                    str(stitched_video),
                ]
            )

        if music_mode is None:
            _run_ffmpeg(["ffmpeg", "-v", "error", "-y", "-i", str(stitched_video), "-c", "copy", str(out_p)])
        else:
            bed_wav = tmp / "bed.wav"
            if music_mode == "synth":
                cuts = [row["t_in"] for row in timeline[1:]]
                grid = music_mod.fit_grid(cuts, total_dur)
                music_mod.write_wav(bed_wav, music_mod.synth_bed(total_dur + 0.1, grid["bpm"], grid["phase"]))
            else:
                _run_ffmpeg(
                    [
                        "ffmpeg", "-v", "error", "-y", "-stream_loop", "-1", "-t", f"{total_dur + 0.1:g}",
                        "-i", str(music_file), "-ac", "2", "-ar", "48000", str(bed_wav),
                    ]
                )
            norm_flt, _, _ = build.normalize(["-i", str(bed_wav)], "[1:a]anull", total_dur)
            _run_ffmpeg(
                [
                    "ffmpeg", "-v", "error", "-y", "-i", str(stitched_video), "-i", str(bed_wav),
                    "-filter_complex", f"[1:a]{norm_flt}[a]",
                    "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                    "-shortest", str(out_p),
                ]
            )

    manifest: dict[str, Any] = {
        "status": "ASSEMBLED",
        "out_video": out_p.name,
        "size": [w, h],
        "fps": fps,
        "duration_s": total_dur,
        "transition": tr_key,
        "transition_duration_s": eff_trans,
        "music": music_file.name if music_file else ("none" if (explicit_silent or yon_silent) else music_mode),
        "timeline": timeline,
    }
    manifest_path = out_p.parent / "tour_manifest.json"

    studio_res: dict[str, Any] | None = None
    studio_failed = False
    target_for_qc = out_p
    if studio_dir is not None:
        already_has_music = music_mode is not None
        strip_music = already_has_music or explicit_silent or yon_silent
        studio_music = None if strip_music else ("synth" if not stills_only else None)
        yon_resolved = _merge_direction(
            yon_p,
            timeline,
            studio_music,
            studio_dir / "yon_resolved.md",
            strip_music=strip_music,
        )
        prof_path = Path(autoedit.__file__).resolve().parent / "styles" / "profile.json"
        cuts = [row["t_in"] for row in timeline[1:]]
        studio_res = autoedit.run(
            out_p,
            studio_dir,
            0.0,
            None,
            f"{w}x{h}",
            prof_path,
            3,
            "realtor_3d",
            None,
            studio_music,
            None if tr_key == "cut" else tr_key,
            yon_resolved,
            stills_only=stills_only,
            broll=True,
            cuts_override=cuts,
            allow_silent=allow_silent,
        )
        studio_out_path = Path(studio_res["output"]) if studio_res.get("output") else None
        studio_status = studio_res.get("status")
        valid_full = ("OFFLINE_VERIFIED", "OFFLINE_VERIFIED_WITH_SKIPS")
        studio_ok = (
            studio_status == "STILLS_READY"
            if stills_only
            else (studio_status in valid_full and studio_out_path is not None and studio_out_path.is_file())
        )
        manifest["studio"] = {
            "status": studio_status,
            "output": studio_out_path.name if studio_out_path else None,
            "rounds": studio_res.get("rounds"),
            "warnings": studio_res.get("warnings"),
        }
        if studio_ok:
            manifest["status"] = str(studio_status)
            if studio_out_path and studio_out_path.is_file():
                target_for_qc = studio_out_path
        else:
            studio_failed = True
            if studio_status in (*valid_full, "STILLS_READY"):
                manifest["status"] = "STUDIO_OUTPUT_MISSING"
            else:
                manifest["status"] = str(studio_status or "STUDIO_FAILED")
            manifest["exit_code"] = 1

    if studio_failed:
        manifest["exit_code"] = 1
    elif run_qc:
        qc_res = qc.audit_video(target_for_qc, allow_silent=allow_silent)
        manifest["qc"] = qc_res
        manifest["exit_code"] = int(qc_res["exit_code"])
    else:
        manifest["exit_code"] = 0

    manifest["manifest"] = manifest_path.name
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy realtor", description="Real-estate property tour assembler and 3D template workflow.")
    sub = ap.add_subparsers(dest="sub", required=True)

    ini = sub.add_parser("init", help="write a bilingual EN/TR listing.md template")
    ini.add_argument("out", type=Path, help="output listing.md path")
    ini.add_argument("--force", action="store_true", help="overwrite an existing listing file")

    asm = sub.add_parser("assemble", help="normalize + stitch multi-room B-roll clips and optionally run Studio realtor_3d")
    asm.add_argument("clips", nargs="+", type=Path, help="ordered room/exterior video clips")
    asm.add_argument("--out", required=True, type=Path, help="stitched tour MP4 path")
    asm.add_argument("--size", default="1080x1920", help="WxH output dimensions (default 1080x1920)")
    asm.add_argument("--fps", type=float, default=30.0)
    asm.add_argument("--clip-dur", type=float, default=2.5, help="trim each clip to at most N seconds (0 keeps full length)")
    asm.add_argument("--transition", default="whip", choices=sorted(VALID_TRANSITIONS))
    asm.add_argument("--trans-dur", type=float, default=0.3)
    asm.add_argument("--music", default=None, help="'synth', audio file path, or 'none'")
    asm.add_argument("--yon", type=Path, default=None, help="listing/direction markdown file (listing.md / yon.md)")
    asm.add_argument("--studio-out", type=Path, default=None, help="run autoedit --broll --format realtor_3d into this directory")
    asm.add_argument("--full", action="store_true", help="when --studio-out is set, encode full MP4 instead of stills-only gate")
    asm.add_argument("--qc", action="store_true", help="run `eyecanndy qc` on the finished tour MP4")
    asm.add_argument("--allow-silent", action="store_true", help="allow silent stream when running --qc without music")

    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0

    if args.sub == "init":
        try:
            p = init_listing(args.out, force=args.force)
        except RealtorError as exc:
            print(json.dumps({"status": "ERROR", "exit_code": 2, "error": str(exc)}), file=sys.stderr)
            return 2
        print(p)
        return 0

    clip_dur = None if args.clip_dur is not None and args.clip_dur <= 0 else args.clip_dur
    try:
        res = assemble_tour(
            args.clips,
            args.out,
            size=args.size,
            fps=args.fps,
            clip_dur=clip_dur,
            transition=args.transition,
            trans_dur=args.trans_dur,
            music=args.music,
            yon=args.yon,
            studio_out=args.studio_out,
            stills_only=not args.full,
            run_qc=args.qc,
            allow_silent=args.allow_silent,
        )
    except (RealtorError, FileNotFoundError, RuntimeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"status": "ERROR", "exit_code": 2, "error": str(exc)}, ensure_ascii=False))
        return 2

    print(json.dumps(res, indent=2, ensure_ascii=False, allow_nan=False))
    if args.studio_out and res.get("studio", {}).get("status") not in ("OFFLINE_VERIFIED", "OFFLINE_VERIFIED_WITH_SKIPS", "STILLS_READY"):
        return 1
    return int(res.get("exit_code", 0))


if __name__ == "__main__":
    raise SystemExit(main())
