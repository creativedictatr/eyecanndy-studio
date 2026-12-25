"""Runnable demo: execute atlas FFmpeg effects and dual-clip transitions with standalone QC."""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

from eyecanndy.effects import apply_effect, list_effects, unavailable_here
from eyecanndy.qc import audit_video


def _make_clip(path: Path, freq: int, duration: float = 2.0) -> None:
    phase = 0.0 if freq < 500 else 1.5
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            (
                f"color=c=0x1e293b:s=160x90:r=30:d={duration:g},format=yuv420p,"
                f"geq=lum='75+14*sin(2*PI*T*0.5+X/30+{phase:g})':cb=138:cr=118,scale=640:360"
            ),
            "-f",
            "lavfi",
            "-i",
            f"aevalsrc=0.21*sin(2*PI*{freq}*t)|0.21*sin(2*PI*{freq}*t):s=48000:d={duration:g}",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
    )


def main() -> int:
    runnable = list_effects()
    print(f"Executable atlas FFmpeg effects: {len(runnable)}")
    with tempfile.TemporaryDirectory(prefix="eyecanndy_fx_demo_") as tmp:
        d = Path(tmp)
        clip_a = d / "clip_a.mp4"
        clip_b = d / "clip_b.mp4"
        _make_clip(clip_a, 440, duration=2.0)
        _make_clip(clip_b, 550, duration=2.0)

        vignette_out = d / "vignette.mp4"
        r1 = apply_effect("vignette", clip_a, vignette_out, run_qc=True)
        assert r1["status"] == "PASS", r1

        whip_out = d / "whip_transition.mp4"
        r2 = apply_effect("whip-transition", clip_a, whip_out, second=clip_b, run_qc=True)
        assert r2["exit_code"] == 0, r2

        statuses = {"vignette": r1["status"], "whip": r2["status"]}
        missing = unavailable_here().get("title-card")
        if missing:
            print(f"title-card is left out: this FFmpeg has no filter {missing[0]}")
        else:
            title_out = d / "title.mp4"
            r3 = apply_effect("title-card", None, title_out, text="ACT ONE", duration=1.5)
            assert r3["exit_code"] == 0, r3
            assert audit_video(title_out, allow_silent=True)["gates"]["no_flash_hazard"] == "PASS"
            statuses["title"] = r3["status"]

        print(json.dumps(statuses, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
