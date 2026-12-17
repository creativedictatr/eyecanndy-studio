"""Offline reproducible example: generate synthetic clips and audit them with ``eyecanndy.qc``."""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

from eyecanndy import qc


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="eyecanndy_qc_example_") as tmp:
        root = Path(tmp)
        clean = root / "clean_demo.mp4"
        strobe = root / "strobe_demo.mp4"

        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=s=640x360:r=30:d=2.0",
                "-f",
                "lavfi",
                "-i",
                "aevalsrc=0.21*sin(2*PI*440*t)|0.21*sin(2*PI*440*t):s=48000:d=2.0",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(clean),
            ],
            check=True,
        )

        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=384x216:r=24:d=0.125",
                "-f",
                "lavfi",
                "-i",
                "color=c=white:s=384x216:r=24:d=0.125",
                "-f",
                "lavfi",
                "-i",
                "aevalsrc=0.21*sin(2*PI*440*t)|0.21*sin(2*PI*440*t):s=48000:d=1.5",
                "-filter_complex",
                "[0:v][1:v]concat=n=2:v=1:a=0,loop=7:6:0[v]",
                "-map",
                "[v]",
                "-map",
                "2:a",
                "-t",
                "1.5",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                str(strobe),
            ],
            check=True,
        )

        clean_report = qc.audit_video(clean)
        strobe_report = qc.audit_video(strobe)
        assert clean_report["status"] == "PASS", clean_report
        assert strobe_report["gates"]["no_flash_hazard"] == "FAIL", strobe_report

        print(json.dumps({"clean": clean_report, "strobe": strobe_report}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
