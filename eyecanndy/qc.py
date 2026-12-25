"""Check a finished video: is the file whole, is the sound right, is anything black, frozen or flashing.

`eyecanndy qc VIDEO` prints the report as text for a person at a terminal and as JSON for a
program. `audit_video()` returns the same report as a dictionary.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from eyecanndy import build, flash_screen, media, safe_zones
from eyecanndy.errors import UserError

LABELS = {
    "container_valid": "File",
    "audio_present": "Sound",
    "loudness_in_band": "Loudness",
    "no_black_or_freeze": "Black or frozen",
    "no_flash_hazard": "Flashing",
}
NOT_CHECKED = [*flash_screen.NOT_CHECKED, "text or faces outside the safe area"]
SOUND_TOL_S = 0.5  # a smaller difference between the ends of picture and sound is normal
LONG_S = 20

Verdict = tuple[str, str]  # PASS, FAIL and so on, and one sentence with the reason and the remedy


def _finite_metric(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    val = float(raw)
    return val if math.isfinite(val) else None


def _describe(info: media.VideoInfo) -> dict[str, Any]:
    return {
        "file": info.path.name,
        "codec_name": info.codec,
        "width": info.width,
        "height": info.height,
        "rotation": info.rotation,
        "fps": round(info.avg_fps, 3) if info.avg_fps else None,
        "duration_s": round(info.duration_s, 3) if info.duration_s else None,
        "color_transfer": info.color_transfer,
    }


def _probe_video(video: Path) -> dict[str, Any] | None:
    try:
        return _describe(media.probe(video))
    except UserError:
        return None


def _same_file_target(src: Path, dst: Path) -> bool:
    try:
        if src.resolve() == dst.resolve():
            return True
    except OSError:
        pass
    if src.exists() and dst.exists():
        try:
            return os.path.samefile(src, dst)
        except OSError:
            return False
    return False


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:] + ("" if text.endswith(".") else ".")


def _error_report(video: Path, message: str, *, container: str = "ERROR") -> dict[str, Any]:
    return {
        "status": "ERROR",
        "exit_code": 2,
        "error": message,
        "video": {"file": video.name},
        "safe_rect": None,
        "skipped_gates": [],
        "all_gates_run": False,
        "metrics": {},
        "gates": {gate: "ERROR" for gate in LABELS} | {"container_valid": container},
        "details": {"container_valid": _sentence(message)},
        "exceptions": [],
        "not_checked": NOT_CHECKED,
        "warnings": [],
    }


def _span(start: float, end: float) -> str:
    return f"{round(start, 2):g}-{round(end, 2):g}"


def _check_file(info: media.VideoInfo, readings: dict[str, build.Reading]) -> Verdict:
    lengths = {"picture": info.duration_s, "sound": info.audio[0].duration_s if info.audio else None}
    for what, part in readings.items():
        if part.end_s is None:
            return "FAIL", f"FFmpeg could not read the {what} ({part.trouble.partition(chr(10))[0][:200] or 'it gave no reason'}). Export the video again."
    for what, part in readings.items():
        if not part.whole:
            whole_s = lengths[what] or 0
            if whole_s - part.end_s > 0.1:
                return "FAIL", (
                    f"The file is cut short or damaged: the {what} ends at {part.end_s:.1f} s of {whole_s:.1f} s. "
                    "Copy or export it again and check the new file."
                )
            return "FAIL", f"The file is damaged: some of the {what} cannot be read. Copy or export it again and check the new file."
    return "PASS", "Complete, it can be read to the end."


def _check_sound(info: media.VideoInfo, sound: build.Reading | None, allow_silent: bool) -> Verdict:
    if sound is None:
        if allow_silent:
            return "SKIPPED", "No sound track, which --allow-silent accepts."
        return "FAIL", "This video has no sound track. Add sound, or use --allow-silent if it is meant to be silent."
    tracks = len(info.audio)
    return "PASS", f"{tracks} sound track{'s' if tracks > 1 else ''}, {sound.end_s or 0:.1f} s long."


def _check_loudness(lufs: float | None, peak: float | None, lufs_min: float, lufs_max: float, max_peak: float) -> Verdict:
    if lufs is None or lufs <= -70 or peak is None:
        return "FAIL", (
            "No loudness could be measured: the sound is silent, damaged or shorter than 0.4 s. "
            "Check the export, or remove the track and use --allow-silent."
        )
    limiter = f"Put a limiter at {max_peak:g} dBTP on the sound"
    change = (lufs_min + lufs_max) / 2 - lufs
    if not lufs_min <= lufs <= lufs_max:
        off = f"louder than the limit of {lufs_max:g}. Lower" if change < 0 else f"quieter than the limit of {lufs_min:g}. Raise"
        too_high = f" {limiter} as well, or its peaks get too high." if peak + change > max_peak else ""
        return "FAIL", f"{lufs:.1f} LUFS is {off} the sound by about {abs(change):.0f} dB and export again.{too_high}"
    if peak > max_peak:
        return "FAIL", f"{lufs:.1f} LUFS is right, but the loudest peak is {peak:.1f} dBTP and the limit is {max_peak:g}. {limiter} and export again."
    return "PASS", f"{lufs:.1f} LUFS, loudest peak {peak:.1f} dBTP."


def _check_black(picture: build.Reading, events: list[dict], allowed: int) -> Verdict:
    if picture.end_s is None:
        return "ERROR", "The picture could not be read."
    if not events:
        more = f" {allowed} part{'s' if allowed > 1 else ''} allowed with --allow." if allowed else ""
        return "PASS", f"No black part of {build.BLACK_MIN_S:g} s or longer and no frozen part of {build.FREEZE_MIN_S:g} s or longer.{more}"
    names = {"black": "Black", "freeze": "Frozen"}
    parts = " ".join(f"{names[e['kind']]} from {e['start']:.2f} to {e['end']:.2f} s." for e in events[:3])
    more = f" {len(events) - 3} more, see metrics.black_or_freeze in the JSON." if len(events) > 3 else ""
    windows = " ".join(f"--allow {_span(e['start'], e['end'])}" for e in events[:3])
    return "FAIL", f"{parts}{more} Cut this out, or allow it if it is meant: {windows}"


def _check_flashing(flash: dict) -> Verdict:
    verdict = flash["verdict"]
    if verdict == "SKIPPED":
        return "SKIPPED", "Not checked because of --skip-flash."
    if verdict not in ("PASS", "FAIL"):
        return verdict, _sentence(flash["error"])
    rule, most = max(flash["max_flashes_in_1s"].items(), key=lambda kv: kv[1])
    if not most:
        return "PASS", "No flashing."
    count = f"{most:g} {'red ' if rule.startswith('red') else ''}flash{'' if most == 1 else 'es'} in one second"
    limit = f"the limit is {flash_screen.MAX_TRANSITIONS // 2}"
    if verdict == "PASS":
        return "PASS", f"At most {count}, {limit}."
    start = flash["worst_window_first_transition_s"][rule]
    repair = "Flash more slowly, on a smaller area or with less contrast."
    if flash["failed"] == ["general_field"]:  # never a quarter of the whole picture: a movement can cause that too
        repair += " If nothing flashes there, fine detail moves too fast, such as scrolled text or a fence: slow the movement down."
    return "FAIL", f"{count} at {start:.1f} s, {limit}. {repair}"


def _sound_warnings(info: media.VideoInfo, picture: build.Reading, sound: build.Reading | None) -> Iterable[str]:
    if len(info.audio) > 1:
        yield f"This file has {len(info.audio)} sound tracks. Only the first was measured, and most apps play only that one. Export the mix as one track."
    if sound is None or not sound.whole or not picture.whole or sound.end_s is None or picture.end_s is None:
        return
    if picture.end_s - sound.end_s > SOUND_TOL_S:
        yield f"The sound ends at {sound.end_s:.1f} s, the picture goes on until {picture.end_s:.1f} s. If this is not meant, check the end of the sound."
    elif sound.end_s - picture.end_s > SOUND_TOL_S:
        yield (
            f"The sound goes on until {sound.end_s:.1f} s, after the picture has ended at {picture.end_s:.1f} s. "
            "Players then show a black or frozen picture. Cut the sound to the length of the picture."
        )


def _expected_s(info: media.VideoInfo, skip_flash: bool) -> float:
    """Measured on four cores with clips from 640x360 to 3840x2160 and up to 100 Mbit/s."""
    frames = (info.duration_s or 0) * (info.avg_fps or info.fps)
    megapixels = info.coded_width * info.coded_height / 1e6
    megabytes = info.path.stat().st_size / 1e6
    if skip_flash:
        return 0.0015 * megapixels * frames + 0.03 * megabytes
    return (0.012 + 0.002 * megapixels) * frames + 0.06 * megabytes


def audit_video(
    video_path: str | Path,
    *,
    lufs_min: float = safe_zones.LUFS_MIN,
    lufs_max: float = safe_zones.LUFS_MAX,
    max_peak: float = safe_zones.MAX_TRUE_PEAK_DBTP,
    allow_silent: bool = False,
    skip_flash: bool = False,
    allow: Iterable[tuple[float, float]] = (),
    progress: Callable[[float], None] | None = None,
    tell: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run every check on a finished SDR video and return the report.

    `allow` lists parts, as start and end in seconds, where black or a still picture is meant.
    `progress` is called with the share of the flash check that is done, 0 to 1. `tell` is
    called with one sentence when the clip is long and the check takes a while.
    """
    video = Path(video_path)
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (lufs_min, lufs_max, max_peak)):
        return _error_report(video, "thresholds must be finite numbers")
    if lufs_min > lufs_max:
        return _error_report(video, f"invalid loudness band: lufs_min ({lufs_min}) > lufs_max ({lufs_max})")
    try:
        windows = [(float(start), float(end)) for start, end in allow]
        if not all(0 <= start < end < math.inf for start, end in windows):
            raise ValueError
    except (TypeError, ValueError):
        return _error_report(video, "an allowed part needs a start and a later end in seconds, for example 0-1.5")

    try:
        info = media.probe(video)
        media.require("ffmpeg")
    except UserError as exc:
        looked_at = video.is_file() and not isinstance(exc, media.ToolMissing)
        return _error_report(video, str(exc), container="FAIL" if looked_at else "ERROR")
    except OSError as exc:
        return _error_report(video, f"FFmpeg could not be started: {exc}")

    if tell and (info.duration_s or 0) > LONG_S:
        tell(f"The clip is {_duration(info.duration_s)} long, the check takes about {_duration(_expected_s(info, skip_flash))}.")
    track = ["-i", media.arg(video), "-map", f"0:{info.audio[0].index}"] if info.audio else []
    flash: dict[str, Any] = {"verdict": "SKIPPED"}
    with ThreadPoolExecutor() as pool:
        picture_job = pool.submit(build.read_picture, info)
        if track:
            sound_job = pool.submit(build.read_sound, info)
            lufs_job = pool.submit(build._integrated_lufs, track)
            peak_job = pool.submit(build.true_peak_dbtp, track)
        if not skip_flash:
            flash = flash_screen.scan_video(str(video), progress=progress)  # the longest part, here so that Ctrl-C ends it at once
    picture = picture_job.result()
    sound = sound_job.result() if track else None
    lufs = _finite_metric(lufs_job.result()) if track else None
    peak = _finite_metric(peak_job.result()) if track else None

    events, exceptions, used = [], [], set()
    for event in picture.events:
        window = next((w for w in windows if build.covered(event, *w)), None)
        if window is None:
            events.append(event)
        else:
            used.add(window)
            exceptions.append(event | {"allowed": _span(*window)})
    warnings = [
        f"--allow {_span(*w)} was not needed: no black or frozen part lies completely inside it." for w in dict.fromkeys(windows) if w not in used
    ]
    warnings += _sound_warnings(info, picture, sound)

    checks = {
        "container_valid": _check_file(info, {"picture": picture} | ({"sound": sound} if sound else {})),
        "audio_present": _check_sound(info, sound, allow_silent),
        "loudness_in_band": _check_loudness(lufs, peak, lufs_min, lufs_max, max_peak)
        if track
        else ("SKIPPED" if allow_silent else "FAIL", "Not measured, there is no sound track."),
        "no_black_or_freeze": _check_black(picture, events, len(exceptions)),
        "no_flash_hazard": _check_flashing(flash),
    }
    gates = {gate: verdict for gate, (verdict, _) in checks.items()}
    skipped = [gate for gate, verdict in gates.items() if verdict == "SKIPPED"]

    if gates["container_valid"] == "FAIL" and picture.end_s is not None:
        status, exit_code = "FAIL", 1  # the rest of a damaged file cannot be checked, but the answer is clear
    elif "ERROR" in gates.values():
        status, exit_code = "ERROR", 2
    elif gates["no_flash_hazard"] == "UNSUPPORTED":
        status, exit_code = "UNSUPPORTED", 2
    elif "FAIL" in gates.values():
        status, exit_code = "FAIL", 1
    elif skipped:
        status, exit_code = "PASS_WITH_SKIPS", 0
    else:
        status, exit_code = "PASS", 0

    return {
        "status": status,
        "exit_code": exit_code,
        "video": _describe(info),
        "safe_rect": safe_zones.safe_rect(info.width, info.height).as_dict(),
        "safe_rect_note": "reference margin box only; arbitrary flattened MP4 pixel overlap is not checked here",
        "skipped_gates": skipped,
        "all_gates_run": not skipped,
        "thresholds": {
            "lufs_min": lufs_min,
            "lufs_max": lufs_max,
            "max_true_peak_dbtp": max_peak,
            "allow_silent": allow_silent,
            "skip_flash": skip_flash,
            "allow": [_span(*w) for w in windows],
            "black_min_s": build.BLACK_MIN_S,
            "freeze_min_s": build.FREEZE_MIN_S,
        },
        "metrics": {
            "has_audio": info.has_audio,
            "audio_tracks": len(info.audio),
            "audio_duration_s": round(sound.end_s, 3) if sound and sound.end_s is not None else None,
            "integrated_lufs": lufs,
            "true_peak_dbtp": peak,
            "black_or_freeze_count": None if picture.end_s is None else len(events),
            "black_or_freeze": events,
            "planned_black": [],
            "flash": flash,
        },
        "gates": gates,
        "details": {gate: reason for gate, (_, reason) in checks.items()},
        "exceptions": exceptions,
        "not_checked": NOT_CHECKED,
        "warnings": warnings,
    }


def _duration(seconds: float) -> str:
    return f"{math.ceil(seconds)} s" if seconds < 90 else f"{seconds / 60:.0f} min"


def _as_text(report: dict[str, Any]) -> str:
    video = report["video"]
    facts = [f"{video['width']}x{video['height']}"]
    if video["fps"]:
        facts.append(f"{video['fps']:g} frames per second")
    if video["duration_s"]:
        facts.append(f"{video['duration_s']:.1f} s")
    lines = [f"{video['file']}: {', '.join(facts)}"]
    lines += [f"{verdict:<11} {LABELS[gate]:<17}{report['details'][gate]}" for gate, verdict in report["gates"].items()]
    lines += [f"Allowed: {e['kind']} from {e['start']:.2f} to {e['end']:.2f} s (--allow {e['allowed']})" for e in report["exceptions"]]
    lines += [f"Note: {w}" for w in report["warnings"]]
    lines.append(f"Not checked: {', '.join(report['not_checked'])}.")
    lines.append(f"Result: {report['status']}, exit code {report['exit_code']}. Use --json for all numbers.")
    return "\n".join(lines)


def _window(text: str) -> tuple[float, float]:
    m = re.fullmatch(r"(\d*\.?\d+)-(\d*\.?\d+)", text.replace(" ", ""))
    if not m or float(m[1]) >= float(m[2]):
        raise argparse.ArgumentTypeError(f"{text!r} is not START-END in seconds, for example 0-1.5")
    return float(m[1]), float(m[2])


def _out_problem(video: Path, out: Path) -> str | None:
    if _same_file_target(video, out):
        return "--out must not target the input video file"
    if out.is_dir():
        return f"--out is a folder: {out}. Give a file name, for example {out / 'qc.json'}"
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        if out.is_file():
            with out.open("rb") as fh:
                if fh.read(1) not in (b"", b"{"):
                    return f"the --out file {out} exists and is not a report. Choose another name"
    except OSError as exc:
        return f"cannot write the --out file {out}: {exc.strerror}. Choose another place"
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="eyecanndy qc",
        description="Check a finished SDR video: whole file, sound, loudness, black or frozen parts, flashing. "
        f"Not checked: {', '.join(NOT_CHECKED)}.",
        epilog="Prints text at a terminal and JSON otherwise. Exit code: 0 all checks passed, 1 a check failed, 2 the check could not run.",
    )
    ap.add_argument("video", type=Path, help="the video file")
    ap.add_argument("--json", action="store_true", help="always print JSON, on one line")
    ap.add_argument("--out", type=Path, metavar="FILE", help="also write the JSON report to this file")
    ap.add_argument("--lufs-min", type=float, default=safe_zones.LUFS_MIN, metavar="LUFS", help="quietest allowed loudness (default %(default)g)")
    ap.add_argument("--lufs-max", type=float, default=safe_zones.LUFS_MAX, metavar="LUFS", help="loudest allowed loudness (default %(default)g)")
    ap.add_argument("--max-peak", type=float, default=safe_zones.MAX_TRUE_PEAK_DBTP, metavar="DBTP", help="highest allowed peak (default %(default)g)")
    ap.add_argument(
        "--allow",
        type=_window,
        action="append",
        default=[],
        metavar="START-END",
        help="seconds in which a black or still picture is meant, for example 0-1.5 for a fade in; can be given more than once",
    )
    ap.add_argument("--allow-silent", action="store_true", help="accept a video without a sound track")
    ap.add_argument("--skip-flash", action="store_true", help="leave out the check for flashing, which takes most of the time")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0

    problem = _out_problem(args.video, args.out) if args.out is not None else None
    if problem:
        report = _error_report(args.video, problem)
    else:
        with flash_screen.percent_line("Flash check") as progress:
            report = audit_video(
                args.video,
                lufs_min=args.lufs_min,
                lufs_max=args.lufs_max,
                max_peak=args.max_peak,
                allow_silent=args.allow_silent,
                skip_flash=args.skip_flash,
                allow=args.allow,
                progress=progress,
                tell=lambda line: print(f"eyecanndy qc: {line}", file=sys.stderr, flush=True),
            )
    exit_code = report["exit_code"]
    if args.out is not None and not problem:
        try:
            args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"eyecanndy qc: the report could not be written to {args.out}: {exc.strerror}", file=sys.stderr)
            exit_code = 2

    if args.json or not sys.stdout.isatty():
        print(json.dumps(report, indent=None if args.json else 2, ensure_ascii=False, allow_nan=False))
    elif "error" in report:
        print(f"eyecanndy qc: {report['error']}", file=sys.stderr)
    else:
        print(_as_text(report))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
