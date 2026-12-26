"""Measure on this computer how long the finished-video check and the atlas take.

    python3 scripts/benchmark.py

It makes its own clips (a moving test pattern, 1080x1920, 30 frames per second) in a
temporary folder and prints JSON. All clip times are seconds on the clock. Camera footage
with much grain and a high bit rate takes longer, because reading it does.
"""

from __future__ import annotations

import json
import os
import platform
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from eyecanndy import atlas_bridge, flash_screen, media, qc
from eyecanndy.errors import UserError

WIDTH, HEIGHT, FPS = 1080, 1920, 30
LENGTHS_S = (2, 10, 30)


def _seconds(work: Callable[[], object]) -> float:
    start = time.perf_counter()
    work()
    return time.perf_counter() - start


def _make_clip(dst: Path, seconds: int) -> None:
    picture = f"testsrc2=s={WIDTH}x{HEIGHT}:r={FPS}:d={seconds}"
    sound = f"aevalsrc=0.21*sin(2*PI*440*t)|0.21*sin(2*PI*440*t):s=48000:d={seconds}"
    inputs = ["-f", "lavfi", "-i", picture, "-f", "lavfi", "-i", sound]
    media.run_ok(["ffmpeg", "-v", "error", "-y", *inputs, *media.H264_COMPAT, "-c:a", "aac", dst], "making the test clip")


def _measure_clip(clip: Path, seconds: int) -> dict:
    report: dict = {}
    flash_s = _seconds(lambda: flash_screen.scan_video(str(clip)))
    without_s = _seconds(lambda: qc.audit_video(clip, skip_flash=True))
    qc_s = _seconds(lambda: report.update(qc.audit_video(clip)))
    return {
        "frames": report["metrics"]["flash"]["frames"],
        "status": report["status"],
        "qc_s": round(qc_s, 1),
        "qc_skip_flash_s": round(without_s, 1),
        "flash_scan_s": round(flash_s, 1),
        "qc_seconds_per_second_of_video": round(qc_s / seconds, 2),
    }


def _measure_atlas() -> dict:
    techniques: list = []
    load_s = _seconds(lambda: techniques.extend(atlas_bridge.load_atlas()))

    def ask() -> None:
        for _ in range(10):
            atlas_bridge.search("crash zoom", limit=10)
            atlas_bridge.shot_plan("fast ecommerce ad with 3D typography")

    return {"entries": len(techniques), "load_ms": round(load_s * 1000, 1), "search_and_shot_plan_ms": round(_seconds(ask) * 100, 2)}


def run_benchmarks(lengths_s: tuple[int, ...] = LENGTHS_S) -> dict:
    atlas = _measure_atlas()  # first, because the atlas file is read only once
    clips = {}
    with tempfile.TemporaryDirectory(prefix="eyecanndy_bench_") as tmp:
        for seconds in lengths_s:
            clip = Path(tmp) / f"{seconds}.mp4"
            _make_clip(clip, seconds)
            clips[f"{WIDTH}x{HEIGHT}_{FPS}fps_{seconds}s"] = _measure_clip(clip, seconds)
    return {
        "environment": {
            "os": f"{platform.system()} {platform.machine()}",
            "cpu_count": os.cpu_count(),
            "python": platform.python_version(),
            "ffmpeg": media.ffmpeg_version(),
        },
        "atlas": atlas,
        "clips": clips,
    }


def main() -> int:
    try:
        media.require("ffmpeg", "ffprobe")
        print(json.dumps(run_benchmarks(), indent=2))
    except UserError as exc:
        print(f"benchmark: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
