"""Footage keeps its colours and its shape on the way from the clip to the frames and the finished video."""

from __future__ import annotations

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from eyecanndy import build, media
from eyecanndy.errors import UserError
from eyecanndy.prep import prep

PATCHES = [(16, 16, 16), (64, 64, 64), (118, 118, 118), (180, 180, 180), (235, 235, 235), (200, 150, 120), (220, 40, 40), (40, 140, 60), (40, 70, 170), (128, 60, 128)]
N = 4
TO_709 = "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
TO_601 = "scale=out_color_matrix=bt601:out_range=tv,format=yuv420p"
TO_HLG = (
    "zscale=min=gbr:rin=pc:pin=bt709:tin=iec61966-2-1:m=gbr:r=pc:p=bt709:t=linear:npl=203,format=gbrpf32le,"
    "zscale=tin=linear:pin=bt709:p=bt2020:t=arib-std-b67:m=bt2020nc:r=tv:npl=203,format=yuv420p10le"
)
HLG_TAGS = ["-color_trc", "arib-std-b67", "-colorspace", "bt2020nc", "-color_primaries", "bt2020", "-color_range", "tv"]
CASES = {
    # name: size of the clip, how its pixels are stored, colour tags in the file, size of the edit
    "tagged_hd": ((1280, 720), TO_709, media.BT709_TAGS, (1280, 720)),
    "untagged_hd": ((1280, 720), TO_709, [], (1280, 720)),
    "hd_to_small_edit": ((1280, 720), TO_709, [], (640, 360)),
    "sd": ((640, 360), TO_601, [], (640, 360)),
    "full_range": ((640, 360), "scale=out_color_matrix=bt601:out_range=pc,format=yuvj420p", ["-color_range", "pc"], (640, 360)),
    "hdr": ((1280, 720), TO_HLG, HLG_TAGS, (640, 360)),
}
HDR_READY = not media.missing_filters(["zscale", "tonemap"])


def _clip(path: Path, size: tuple[int, int], vf: str, tags: list[str]) -> Path:
    w, h = size
    img = np.zeros((h, w, 3), np.uint8)
    step = w // len(PATCHES)
    for i, colour in enumerate(PATCHES):
        img[:, i * step : (i + 1) * step] = colour
    raw_in = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", "30", "-i", "-"]
    cmd = ["ffmpeg", "-v", "error", "-y", *raw_in, "-vf", vf, "-c:v", "libx264", "-qp", "0", *tags, str(path)]
    subprocess.run(cmd, input=img.tobytes() * N, check=True)
    return path


def _as_shown(video: Path) -> np.ndarray:
    """The first picture as a player shows it: by the file's tags, or by its size when it has none."""
    info = media.probe(video)
    vf = f"scale=in_color_matrix={info.matrix}:in_range=tv:out_range=pc,format=rgb24"
    cmd = ["ffmpeg", "-v", "error", "-i", str(video), "-vf", vf, "-frames:v", "1", "-f", "rawvideo", "-"]
    return np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.uint8).reshape(info.height, info.width, 3)


def _shift(img: np.ndarray) -> float:
    h, w = img.shape[:2]
    s = w // len(PATCHES)
    got = [np.median(img[h // 4 : 3 * h // 4, i * s + s // 4 : (i + 1) * s - s // 4], axis=(0, 1)) for i in range(len(PATCHES))]
    return float(np.abs(np.array(got) - np.array(PATCHES)).mean())


def _run_case(root: Path, name: str) -> dict:
    size, vf, tags, (w, h) = CASES[name]
    clip = _clip(root / f"{name}.mp4", size, vf, tags)
    work = root / name
    receipt = prep(str(clip), work, 0.0, N / 30, f"{w}x{h}", None, None, fps=30, broll=True)
    plan = {"fps": 30, "duration": N / 30, "size": [w, h], "camera": {"overscan": 1.0}, "elements": [], "qa": {"face_rows": [h // 5, h // 2], "safe": [0, 0, w, h]}}
    (work / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    out = root / f"{name}_out.mp4"
    build.build(work, work / "plan.json", out)
    return {"receipt": receipt, "work": work, "out": out}


@pytest.fixture(scope="module")
def results(tmp_path_factory: pytest.TempPathFactory) -> dict:
    root = tmp_path_factory.mktemp("colour")
    names = [n for n in CASES if n != "hdr" or HDR_READY]
    with ThreadPoolExecutor(3) as pool:
        return dict(zip(names, pool.map(lambda n: _run_case(root, n), names)))


@pytest.mark.parametrize("name", [n for n in CASES if n != "hdr"])
def test_colours_survive_preparation_and_build(results: dict, name: str) -> None:
    case = results[name]
    frame = np.asarray(Image.open(case["work"] / "frames" / "00001.png").convert("RGB"))
    assert _shift(frame) < 3, "the frames differ from the clip"
    assert _shift(_as_shown(case["out"])) < 3, "the finished video differs from the clip"
    info = media.probe(case["out"])
    assert (info.color_space, info.color_primaries, info.color_transfer, info.color_range) == ("bt709", "bt709", "bt709", "tv")
    assert "warnings" not in case["receipt"]


@pytest.mark.skipif(not HDR_READY, reason="this FFmpeg has no zscale")
def test_hdr_clip_is_converted_and_says_so(results: dict) -> None:
    case = results["hdr"]
    frame = np.asarray(Image.open(case["work"] / "frames" / "00001.png").convert("RGB"))
    assert _shift(frame) < 10
    assert _shift(_as_shown(case["out"])) < 10
    said = " ".join(case["receipt"]["warnings"])
    assert "HDR" in said and "HLG" in said and "hdr.mp4" in said
    written = json.loads((case["work"] / "prep_receipt.json").read_text(encoding="utf-8"))
    assert written["warnings"] == case["receipt"]["warnings"] and written["hdr_input"] == "arib-std-b67"


def test_hdr_clip_without_the_filter_stops_before_any_work(tmp_path: Path, monkeypatch) -> None:
    clip = tmp_path / "phone.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=gray:s=64x64:r=30:d=0.1", "-pix_fmt", "yuv420p", *HLG_TAGS, str(clip)], check=True)
    monkeypatch.setattr(media, "filters", lambda: frozenset({"scale"}))
    with pytest.raises(UserError, match=r"phone\.mp4 is an HDR clip"):
        prep(str(clip), tmp_path / "work", 0.0, 0.1, "64x64", None, None, broll=True)
    assert not (tmp_path / "work").exists()


def test_wide_pixels_keep_their_shape(tmp_path: Path) -> None:
    clip = tmp_path / "hdv.mp4"
    # 320x180 stored, shown at 640x180: the box is stored 40 wide and 80 high, and shown as a square
    box = "color=black:s=320x180:r=30:d=0.1,drawbox=x=140:y=50:w=40:h=80:color=white:t=fill,setsar=2"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", box, "-pix_fmt", "yuv420p", str(clip)], check=True)
    prep(str(clip), tmp_path / "work", 0.0, 0.1, "640x180", None, None, broll=True)
    x0, y0, x1, y1 = Image.open(tmp_path / "work" / "frames" / "00001.png").convert("L").point(lambda v: 255 if v > 127 else 0).getbbox()
    assert abs((x1 - x0) - 80) <= 2 and abs((y1 - y0) - 80) <= 2


def test_own_filter_graph_works_on_a_clip_without_sound(tmp_path: Path) -> None:
    clip = _clip(tmp_path / "mute.mp4", (640, 360), TO_601, [])
    work = tmp_path / "work"
    prep(str(clip), work, 0.0, N / 30, "640x360", None, "[0:v]null[v]", broll=True)
    assert _shift(np.asarray(Image.open(work / "frames" / "00001.png").convert("RGB"))) < 3
