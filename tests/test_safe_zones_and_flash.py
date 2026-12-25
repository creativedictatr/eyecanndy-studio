"""Tests for aspect-aware safe zones and self-contained photosensitivity flash scanning."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from PIL import Image

from eyecanndy import core, flash_screen, safe_zones


def test_safe_rect_all_aspects() -> None:
    v = safe_zones.safe_rect(1080, 1920)
    assert v.aspect_class == "vertical_9_16"
    assert (v.x0, v.y0, v.x1, v.y1) == (120, 288, 888, 1248)

    p = safe_zones.safe_rect(1080, 1350)
    assert p.aspect_class == "portrait_4_5"
    assert p.contains_box(100, 200, 900, 1100)

    s = safe_zones.safe_rect(1080, 1080)
    assert s.aspect_class == "square_1_1"

    w = safe_zones.safe_rect(1920, 1080)
    assert w.aspect_class == "landscape_16_9"
    assert (w.x0, w.y0, w.x1, w.y1) == (96, 65, 1824, 950)


def test_effective_safe_respects_wide_and_vertical() -> None:
    eff_v, floor_v = core.effective_safe([10, 10, 1070, 1910], 1080, 1920)
    assert floor_v == (120, 288, 888, 1248)
    assert eff_v == floor_v

    eff_w, floor_w = core.effective_safe([20, 20, 1900, 1060], 1920, 1080)
    assert floor_w == (96, 65, 1824, 950)
    assert eff_w == floor_w


def test_text_where_an_app_writes_its_caption_is_outside() -> None:
    """At 1400 of 1920 the name and the caption of the post cover the picture. A plan cannot ask for more room."""
    wide_open, _ = core.effective_safe([0, 0, 1080, 1920], 1080, 1920)
    for y, inside in ((1150, True), (1400, False)):
        drawn = Image.new("L", (1080, 1920), 0)
        drawn.paste(255, (300, y, 700, y + 50))
        assert (core.outside_safe(drawn, wide_open) == 0) is inside


def test_flash_screen_pass_and_fail(tmp_path: Path, capsys) -> None:
    calm = tmp_path / "calm.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=navy:s=384x216:r=30:d=1.0", "-pix_fmt", "yuv420p", str(calm)],
        check=True,
    )
    assert flash_screen.main(["--video", str(calm)]) == 0
    res_pass = json.loads(capsys.readouterr().out)
    assert res_pass["verdict"] == "PASS"

    strobe = tmp_path / "strobe.mp4"
    # Fast synthetic alternating black/white strobe at 10 Hz (> 3 flashes/s threshold).
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=384x216:r=30:d=0.05",
            "-f", "lavfi", "-i", "color=c=white:s=384x216:r=30:d=0.05",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0,loop=11:3:0",
            "-pix_fmt", "yuv420p", str(strobe),
        ],
        check=True,
    )
    assert flash_screen.main(["--video", str(strobe)]) == 1
    res_fail = json.loads(capsys.readouterr().out)
    assert res_fail["verdict"] == "FAIL"
    assert res_fail["itu_fail"] is True


def test_flash_screen_red_boundary_ramp_and_hdr(tmp_path: Path, capsys) -> None:
    red_strobe = tmp_path / "red_strobe.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=#ff0000:s=384x216:r=30:d=0.1",
            "-f", "lavfi", "-i", "color=c=#080000:s=384x216:r=30:d=0.1",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0,loop=6:6:0",
            "-pix_fmt", "yuv420p", str(red_strobe),
        ],
        check=True,
    )
    assert flash_screen.main(["--video", str(red_strobe)]) == 1
    red_res = json.loads(capsys.readouterr().out)
    assert red_res["verdict"] == "FAIL"

    ramp = tmp_path / "ramp.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=gray:s=384x216:r=30:d=2.0,fade=t=in:st=0:d=2",
            "-pix_fmt", "yuv420p", str(ramp),
        ],
        check=True,
    )
    assert flash_screen.main(["--video", str(ramp)]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "PASS"

    calm_2hz = tmp_path / "calm_2hz.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=384x216:r=24:d=0.25",
            "-f", "lavfi", "-i", "color=c=white:s=384x216:r=24:d=0.25",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0,loop=2:12:0",
            "-pix_fmt", "yuv420p", str(calm_2hz),
        ],
        check=True,
    )
    assert flash_screen.main(["--video", str(calm_2hz)]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "PASS"

    hdr = tmp_path / "hdr_pq.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=384x216:r=24:d=0.5",
            "-c:v", "libx264", "-pix_fmt", "yuv420p10le",
            "-x264-params", "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc",
            str(hdr),
        ],
        check=True,
    )
    assert flash_screen.main(["--video", str(hdr)]) == 2
    assert json.loads(capsys.readouterr().out)["verdict"] == "UNSUPPORTED"


def test_flash_screen_exact_3hz_pass_4hz_fail_and_hlg_unsupported(tmp_path: Path, capsys) -> None:
    # Exact 3 Hz alternating black/white at 24 fps -> 3 flashes/s PASS (6 transitions < 1s? worst <= 6)
    f3 = tmp_path / "f3hz.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=384x216:r=24:d=0.166667",
            "-f", "lavfi", "-i", "color=c=white:s=384x216:r=24:d=0.166667",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0,loop=5:8:0",
            "-t", "1.5", "-pix_fmt", "yuv420p", str(f3),
        ],
        check=True,
    )
    assert flash_screen.main(["--video", str(f3)]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "PASS"

    # 4 Hz alternating black/white at 24 fps -> 4 flashes/s FAIL (> 3 threshold)
    f4 = tmp_path / "f4hz.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=384x216:r=24:d=0.125",
            "-f", "lavfi", "-i", "color=c=white:s=384x216:r=24:d=0.125",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0,loop=7:6:0",
            "-t", "1.5", "-pix_fmt", "yuv420p", str(f4),
        ],
        check=True,
    )
    assert flash_screen.main(["--video", str(f4)]) == 1
    assert json.loads(capsys.readouterr().out)["verdict"] == "FAIL"

    # HLG arib-std-b67 fails closed with exit 2 UNSUPPORTED
    hlg = tmp_path / "hdr_hlg.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=384x216:r=24:d=0.5",
            "-c:v", "libx264", "-pix_fmt", "yuv420p10le",
            "-x264-params", "colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc",
            str(hlg),
        ],
        check=True,
    )
    assert flash_screen.main(["--video", str(hlg)]) == 2
    assert json.loads(capsys.readouterr().out)["verdict"] == "UNSUPPORTED"
