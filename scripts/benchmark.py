"""Deterministic offline benchmarks for Eyecanndy Studio atlas and SDR video QC."""

from __future__ import annotations

import json
import os
import platform
import subprocess
import tempfile
import time
from pathlib import Path

from eyecanndy import atlas_bridge, flash_screen, qc


def _ffmpeg_version() -> str:
    out = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, check=False).stdout
    return out.splitlines()[0].strip() if out else "unknown"


def _synth_clip(dst: Path, width: int, height: int, duration_s: float = 2.0, fps: int = 30) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=s={width}x{height}:r={fps}:d={duration_s}",
            "-f",
            "lavfi",
            "-i",
            f"aevalsrc=0.21*sin(2*PI*440*t)|0.21*sin(2*PI*440*t):s=48000:d={duration_s}",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(dst),
        ],
        check=True,
    )


def run_benchmarks() -> dict:
    t0 = time.perf_counter()
    atlas_bridge._cached_load.cache_clear()
    techniques = atlas_bridge.load_atlas()
    atlas_cold_ms = round((time.perf_counter() - t0) * 1000, 2)

    t1 = time.perf_counter()
    for _ in range(10):
        atlas_bridge.search("crash zoom", limit=10)
        atlas_bridge.shot_plan("fast ecommerce ad with 3D typography")
    atlas_warm_avg_ms = round(((time.perf_counter() - t1) * 1000) / 10, 3)

    clip_results = {}
    with tempfile.TemporaryDirectory(prefix="eyecanndy_bench_") as tmp:
        root = Path(tmp)
        for label, (w, h) in (("sd_640x360_2s", (640, 360)), ("vertical_1080x1920_2s", (1080, 1920))):
            clip = root / f"{label}.mp4"
            _synth_clip(clip, w, h, duration_s=2.0, fps=30)

            tf0 = time.perf_counter()
            flash_res = flash_screen.scan_video(str(clip))
            flash_ms = round((time.perf_counter() - tf0) * 1000, 1)

            tq0 = time.perf_counter()
            qc_res = qc.audit_video(clip)
            qc_ms = round((time.perf_counter() - tq0) * 1000, 1)

            frames = int(flash_res.get("frames") or 60)
            clip_results[label] = {
                "frames": frames,
                "flash_scan_ms": flash_ms,
                "flash_scan_fps": round(frames / max(flash_ms / 1000.0, 1e-6), 1),
                "full_qc_ms": qc_ms,
                "full_qc_status": qc_res["status"],
                "realtime_factor_x": round(2000.0 / max(qc_ms, 1e-3), 2),
            }

    return {
        "environment": {
            "os": f"{platform.system()} {platform.machine()}",
            "cpu_count": os.cpu_count(),
            "python": platform.python_version(),
            "ffmpeg": _ffmpeg_version(),
        },
        "atlas": {
            "entries": len(techniques),
            "cold_load_ms": atlas_cold_ms,
            "warm_search_plus_plan_ms": atlas_warm_avg_ms,
        },
        "clips": clip_results,
    }


def main() -> int:
    print(json.dumps(run_benchmarks(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
