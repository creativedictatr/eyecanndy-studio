"""Runnable demo: join two room clips into a property tour with whip transitions and the built-in music.

The listing is passed too. Its text is drawn only in the version with graphics, which needs the
renderer and `studio_out=`; the result names that text in "warnings".
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

from eyecanndy.realtor import assemble_tour, init_listing


def _make_room_clip(path: Path, phase: float, duration: float = 1.8) -> None:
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
                f"color=c=0x1e293b:s=90x160:r=30:d={duration:g},format=yuv420p,"
                f"geq=lum='75+14*sin(2*PI*T*0.5+Y/30+{phase:g})':cb=138:cr=118,scale=720:1280"
            ),
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="eyecanndy_realtor_demo_") as tmp:
        d = Path(tmp)
        listing = init_listing(d / "listing.md")
        listing.write_text(
            listing.read_text(encoding="utf-8") + "Headline: Urla Terrace Villa\nPrice: $420,000\nArea: 145 m²\nRooms: 3+1\n",
            encoding="utf-8",
        )
        clip1 = d / "01_exterior.mp4"
        clip2 = d / "02_living_room.mp4"
        _make_room_clip(clip1, 0.0)
        _make_room_clip(clip2, 1.5)

        res = assemble_tour(
            [clip1, clip2],
            d / "property_tour.mp4",
            size="720x1280",
            clip_dur=1.6,
            transition="whip",
            trans_dur=0.25,
            music="synth",
            yon=listing,
            run_qc=True,
        )
        assert res["qc"]["status"] == "PASS", res
        shown = {"duration_s": res["duration_s"], "timeline": res["timeline"], "qc": res["qc"]["status"], "warnings": res["warnings"]}
        print(json.dumps(shown, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
