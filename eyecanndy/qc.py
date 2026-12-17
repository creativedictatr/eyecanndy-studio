"""Standalone binary quality-control audit for finished SDR video files.

Checks container geometry (deriving reference safe_rect coordinates for external
pipelines; pixel-level safe-zone/face-clear overlay gating runs during
``eyecanndy build``), audio stream presence, EBU R128 loudness and true peak,
black/freeze frames, and ITU-R BT.1702-3 / WCAG 2.2 SC 2.3.1 photosensitivity
flashes.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
from pathlib import Path
from typing import Any

from eyecanndy import build, flash_screen, safe_zones

FFPROBE_TIMEOUT_S = 60


def _parse_rate(rate_raw: object) -> float | None:
    if not rate_raw or rate_raw in ("0/0", "N/A"):
        return None
    text = str(rate_raw).strip()
    if "/" in text:
        try:
            num_s, den_s = text.split("/", 1)
            den = float(den_s)
            return round(float(num_s) / den, 3) if den > 0 else None
        except ValueError:
            return None
    try:
        val = float(text)
        return round(val, 3) if val > 0 else None
    except ValueError:
        return None


def _parse_float(raw: object) -> float | None:
    if raw is None or raw == "N/A":
        return None
    try:
        val = round(float(str(raw)), 3)
        return val if math.isfinite(val) else None
    except ValueError:
        return None


def _finite_metric(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    val = float(raw)
    return val if math.isfinite(val) else None


def _probe_video(video: Path) -> dict[str, Any] | None:
    if not video.is_file():
        return None
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height,avg_frame_rate,duration,color_transfer,codec_name:format=duration",
                "-of",
                "json",
                str(video),
            ],
            capture_output=True,
            text=True,
            timeout=FFPROBE_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    try:
        payload = json.loads(proc.stdout or "{}")
    except ValueError:
        return None
    streams = payload.get("streams") or []
    if not streams:
        return None
    st = streams[0]
    width = int(st.get("width") or 0)
    height = int(st.get("height") or 0)
    if width <= 0 or height <= 0:
        return None
    fmt = payload.get("format") or {}
    return {
        "file": video.name,
        "codec_name": st.get("codec_name"),
        "width": width,
        "height": height,
        "fps": _parse_rate(st.get("avg_frame_rate")),
        "duration_s": _parse_float(st.get("duration")) or _parse_float(fmt.get("duration")),
        "color_transfer": st.get("color_transfer"),
    }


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


def _error_report(video: Path, message: str) -> dict[str, Any]:
    return {
        "status": "ERROR",
        "exit_code": 2,
        "error": message,
        "video": {"file": video.name},
        "safe_rect": None,
        "skipped_gates": [],
        "all_gates_run": False,
        "metrics": {},
        "gates": {
            "container_valid": "FAIL",
            "audio_present": "ERROR",
            "loudness_in_band": "ERROR",
            "no_black_or_freeze": "ERROR",
            "no_flash_hazard": "ERROR",
        },
    }


def audit_video(
    video_path: str | Path,
    *,
    lufs_min: float = safe_zones.LUFS_MIN,
    lufs_max: float = safe_zones.LUFS_MAX,
    max_peak: float = safe_zones.MAX_TRUE_PEAK_DBTP,
    allow_silent: bool = False,
    skip_flash: bool = False,
) -> dict[str, Any]:
    """Run standalone binary QC gates on an SDR video file and return a JSON-serializable report."""
    video = Path(video_path)
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (lufs_min, lufs_max, max_peak)):
        return _error_report(video, "thresholds must be finite numbers")
    if lufs_min > lufs_max:
        return _error_report(video, f"invalid loudness band: lufs_min ({lufs_min}) > lufs_max ({lufs_max})")

    meta = _probe_video(video)
    if meta is None:
        return _error_report(video, f"unreadable video, missing stream, or ffprobe unavailable: {video.name}")

    rect = safe_zones.safe_rect(meta["width"], meta["height"]).as_dict()
    has_audio = build._has_audio(video)

    if has_audio:
        integrated_lufs = _finite_metric(build._integrated_lufs(["-i", str(video)]))
        true_peak_dbtp = _finite_metric(build.true_peak_dbtp(["-i", str(video)]))
        audio_present = "PASS"
        loudness_ok = (
            integrated_lufs is not None
            and lufs_min <= integrated_lufs <= lufs_max
            and true_peak_dbtp is not None
            and true_peak_dbtp <= max_peak
        )
        loudness_in_band = "PASS" if loudness_ok else "FAIL"
    else:
        integrated_lufs = None
        true_peak_dbtp = None
        audio_present = "SKIPPED" if allow_silent else "FAIL"
        loudness_in_band = "SKIPPED" if allow_silent else "FAIL"

    black_count, planned_black = build.scan_black_freeze(video)
    if black_count is None:
        no_black_or_freeze = "ERROR"
    else:
        no_black_or_freeze = "PASS" if black_count == 0 else "FAIL"

    if skip_flash:
        flash_res: dict[str, Any] = {"verdict": "SKIPPED"}
        no_flash_hazard = "SKIPPED"
    else:
        flash_res = flash_screen.scan_video(str(video))
        verdict = flash_res.get("verdict")
        if verdict == "PASS":
            no_flash_hazard = "PASS"
        elif verdict == "FAIL":
            no_flash_hazard = "FAIL"
        elif verdict == "UNSUPPORTED":
            no_flash_hazard = "UNSUPPORTED"
        else:
            no_flash_hazard = "ERROR"

    gates = {
        "container_valid": "PASS",
        "audio_present": audio_present,
        "loudness_in_band": loudness_in_band,
        "no_black_or_freeze": no_black_or_freeze,
        "no_flash_hazard": no_flash_hazard,
    }
    skipped = [name for name, val in gates.items() if val == "SKIPPED"]

    if "ERROR" in gates.values():
        status, exit_code = "ERROR", 2
    elif no_flash_hazard == "UNSUPPORTED":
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
        "video": meta,
        "safe_rect": rect,
        "safe_rect_note": "reference margin box only; arbitrary flattened MP4 pixel overlap is not checked here",
        "skipped_gates": skipped,
        "all_gates_run": not skipped,
        "thresholds": {
            "lufs_min": lufs_min,
            "lufs_max": lufs_max,
            "max_true_peak_dbtp": max_peak,
            "allow_silent": allow_silent,
            "skip_flash": skip_flash,
        },
        "metrics": {
            "has_audio": has_audio,
            "integrated_lufs": integrated_lufs,
            "true_peak_dbtp": true_peak_dbtp,
            "black_or_freeze_count": black_count,
            "planned_black": planned_black,
            "flash": flash_res,
        },
        "gates": gates,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="eyecanndy qc",
        description="Run standalone audio, black/freeze, reference safe-rect, and flash QC on any SDR video.",
    )
    ap.add_argument("video", type=Path, help="input video file to audit")
    ap.add_argument("--json", action="store_true", help="emit compact single-line JSON on stdout")
    ap.add_argument("--out", type=Path, default=None, help="write full JSON report to this path")
    ap.add_argument("--lufs-min", type=float, default=safe_zones.LUFS_MIN)
    ap.add_argument("--lufs-max", type=float, default=safe_zones.LUFS_MAX)
    ap.add_argument("--max-peak", type=float, default=safe_zones.MAX_TRUE_PEAK_DBTP)
    ap.add_argument("--allow-silent", action="store_true", help="skip audio checks when audio stream is absent")
    ap.add_argument("--skip-flash", action="store_true", help="skip ITU-R BT.1702-3 / WCAG 2.2 flash scan")
    try:
        args = ap.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0

    if args.out is not None and _same_file_target(args.video, args.out):
        err = _error_report(args.video, "--out must not target the input video file")
        print(json.dumps(err, indent=None if args.json else 2, ensure_ascii=False, allow_nan=False))
        return 2

    report = audit_video(
        args.video,
        lufs_min=args.lufs_min,
        lufs_max=args.lufs_max,
        max_peak=args.max_peak,
        allow_silent=args.allow_silent,
        skip_flash=args.skip_flash,
    )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")

    print(json.dumps(report, indent=None if args.json else 2, ensure_ascii=False, allow_nan=False))
    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
