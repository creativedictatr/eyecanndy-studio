"""What leaves the studio for another editing program: timeline files, the DaVinci Resolve export and its menu script."""

from __future__ import annotations

import json
import subprocess
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

import pytest

from eyecanndy import interchange, media
from eyecanndy.errors import UserError

RATES = ("24000/1001", "24", "25", "30000/1001", "30", "50", "60000/1001", "60")


def _ff(*args: object) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True, stdin=subprocess.DEVNULL)


def _clip(path: Path, *, rate: str = "30", frames: int = 30, size: str = "320x180", sound_s: float = 0.0) -> Path:
    sound = ["-f", "lavfi", "-i", f"sine=440:d={sound_s}", "-c:a", "aac", "-ac", "2"] if sound_s else []
    _ff("-f", "lavfi", "-i", f"testsrc2=s={size}:r={rate}", *sound, "-frames:v", frames, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", path)
    return path


def _seconds(raw: str) -> Fraction:
    assert raw.endswith("s")
    return Fraction(raw[:-1])


def _frame_of(tc: str, rate: Fraction) -> int:
    """Timecode back to a frame number, counted the slow way: drop-frame leaves out numbers, never pictures."""
    base, drop = round(rate), tc[8] == ";"
    h, m, s, f = int(tc[0:2]), int(tc[3:5]), int(tc[6:8]), int(tc[9:])
    skipped = {30: 2, 60: 4}[base] * sum(1 for k in range(1, h * 60 + m + 1) if k % 10) if drop else 0
    return ((h * 60 + m) * 60 + s) * base + f - skipped


def _edl(path: Path, rate: Fraction) -> tuple[list[tuple[int, ...]], str]:
    text = path.read_text(encoding="utf-8")
    rows = [ln.split() for ln in text.splitlines() if ln[:3].isdigit()]
    return [tuple(_frame_of(tc, rate) for tc in row[4:8]) for row in rows], text


def _write(clip: Path, keep: list, out: Path, size: tuple[int, int] = (180, 320)) -> list[Path]:
    """As autoedit calls it: the size is the one of the finished video, the length the one the container names."""
    info = media.probe(clip)
    out.mkdir(exist_ok=True)
    return interchange.write_all({"keep": keep}, info.fps, clip, *size, info.duration_s, out)


@pytest.fixture(scope="module")
def timelines(tmp_path_factory: pytest.TempPathFactory) -> dict:
    root = tmp_path_factory.mktemp("rates")

    def make(raw: str) -> tuple:
        rate, name = Fraction(raw), raw.replace("/", "_")
        clip = _clip(root / f"{name} & \"café\".mp4", rate=raw, frames=60, sound_s=2.6)
        cuts = [(3, 17), (20, 21), (41, 60)]
        # Seconds as cut_plan.json holds them: rounded, and the last one a little behind the end of the picture.
        keep = [[round(float(a / rate), 4), round(float(b / rate), 4)] for a, b in cuts]
        keep[-1][1] = round(float(62 / rate), 4)
        return rate, clip, cuts, _write(clip, keep, root / name)

    with ThreadPoolExecutor(3) as pool:
        return dict(zip(RATES, pool.map(make, RATES), strict=True))


@pytest.mark.parametrize("raw", RATES)
def test_the_three_files_name_the_same_frames_at_every_rate(timelines: dict, raw: str) -> None:
    rate, clip, cuts, written = timelines[raw]
    assert [p.name for p in written] == ["cut.edl", "cut.fcpxml", "cut.otio"] and all(p.is_file() for p in written)
    places = [(a, b, sum(d - c for c, d in cuts[:k])) for k, (a, b) in enumerate(cuts)]

    rows, text = _edl(written[0], rate)
    assert rows == [(a, b, at, at + b - a) for a, b, at in places]
    drop = raw in ("30000/1001", "60000/1001")
    assert ("FCM: DROP FRAME" if drop else "FCM: NON-DROP FRAME") in text.splitlines()
    assert (";" in text) == drop and text.count(" AA/V ") == 3 and f"* FROM CLIP NAME: {clip.name}" in text

    xml = ET.parse(written[1]).getroot()
    formats = {f.get("id"): f for f in xml.iter("format")}
    assert {_seconds(f.get("frameDuration")) for f in formats.values()} == {1 / rate}
    parts = [(_seconds(c.get("start")) * rate, _seconds(c.get("duration")) * rate, _seconds(c.get("offset")) * rate) for c in xml.iter("asset-clip")]
    assert parts == [(a, b - a, at) for a, b, at in places]
    asset, sequence = xml.find(".//asset"), xml.find(".//sequence")
    assert _seconds(asset.get("duration")) * rate == 60 and asset.get("hasAudio") == "1"
    assert _seconds(sequence.get("duration")) * rate == sum(b - a for a, b in cuts)
    assert sequence.get("tcFormat") == ("DF" if drop else "NDF")

    timeline = json.loads(written[2].read_text(encoding="utf-8"))
    tracks = timeline["tracks"]["children"]
    assert [t["kind"] for t in tracks] == ["Video", "Audio"]
    for track in tracks:
        spans = [(c["source_range"]["start_time"], c["source_range"]["duration"]) for c in track["children"]]
        assert [(s["value"], d["value"]) for s, d in spans] == [(a, b - a) for a, b in cuts]
        assert {t["rate"] for pair in spans for t in pair} == {float(rate)}
        for c in track["children"]:
            assert c["media_references"]["DEFAULT_MEDIA"]["available_range"]["duration"]["value"] == 60


def test_the_source_and_the_timeline_keep_their_own_sizes(timelines: dict) -> None:
    xml = ET.parse(timelines["25"][3][1]).getroot()
    size = {f.get("id"): (f.get("width"), f.get("height")) for f in xml.iter("format")}
    assert size[xml.find(".//asset").get("format")] == ("320", "180")
    assert size[xml.find(".//sequence").get("format")] == ("180", "320")


def test_a_silent_clip_gets_no_sound_lane(tmp_path: Path) -> None:
    edl, fcpxml, otio = _write(_clip(tmp_path / "silent.mp4"), [[0.0, 1.0]], tmp_path)
    assert " AA/V " not in edl.read_text(encoding="utf-8") and " V " in edl.read_text(encoding="utf-8")
    assert "hasAudio" not in fcpxml.read_text(encoding="utf-8")
    assert [t["kind"] for t in json.loads(otio.read_text(encoding="utf-8"))["tracks"]["children"]] == ["Video"]


@pytest.mark.parametrize("raw", ["30000/1001", "60000/1001", "24000/1001"])
def test_timecode_of_a_long_clip(raw: str) -> None:
    rate = Fraction(raw)
    for minutes in (1, 9, 10, 11, 60, 61):
        for frame in range(minutes * 60 * round(rate) - 70, minutes * 60 * round(rate) + 8):
            tc = interchange.timecode(frame, rate)
            assert _frame_of(tc, rate) == frame
            assert not (tc[8] == ";" and tc[6:] in (";00", "00;00", "00;01") and int(tc[3:5]) % 10), f"{tc} does not exist"
    if raw == "30000/1001":
        assert interchange.timecode(1799, rate) == "00:00:59;29" and interchange.timecode(1800, rate) == "00:01:00;02"
        assert interchange.timecode(17982, rate) == "00:10:00;00" and interchange.timecode(107892, rate) == "01:00:00;00"


def test_a_rate_that_an_edl_cannot_say_leaves_only_the_edl_out(tmp_path: Path) -> None:
    written = _write(_clip(tmp_path / "slow.mp4", rate="25/2", frames=25), [[0.0, 2.0]], tmp_path)
    assert [p.name for p in written] == ["cut.fcpxml", "cut.otio"]


def test_a_cut_without_a_frame_is_an_error_and_not_silence(tmp_path: Path) -> None:
    clip = _clip(tmp_path / "clip.mp4")
    for keep in ([], [[5.0, 6.0]]):
        with pytest.raises(UserError, match=r"clip\.mp4"):
            _write(clip, keep, tmp_path / "out")
    assert not list((tmp_path / "out").iterdir())
