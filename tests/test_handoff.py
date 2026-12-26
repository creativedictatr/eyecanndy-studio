"""What leaves the studio for another editing program: timeline files, the DaVinci Resolve export and its menu script."""

from __future__ import annotations

import json
import math
import os
import re
import runpy
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from eyecanndy import __main__ as cli
from eyecanndy import build, core, interchange, media, resolve_handoff, station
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


# ---- DaVinci Resolve export ----

PATCHES = [(16, 16, 16), (118, 118, 118), (235, 235, 235), (220, 40, 40), (40, 140, 60), (40, 70, 170), (200, 150, 120), (128, 60, 128)]
W, H, N = 320, 180, 6
STEP = W // len(PATCHES)
TO_709 = f"scale=out_color_matrix=bt709:out_range=tv:{core.EXACT_COLOURS},format=yuv420p,{media.BT709}"
LAYER_FILES = ["v1_footage.mov", "v2_back.mov", "v3_person.mov", "v4_front.mov", "v5_master.mov"]


def _json(path: Path, data: object) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _patches() -> Image.Image:
    img = np.zeros((H, W, 3), np.uint8)
    for i, colour in enumerate(PATCHES):
        img[:, i * STEP : (i + 1) * STEP] = colour
    return Image.fromarray(img)


@pytest.fixture(scope="module")
def finished(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A finished edit as autoedit leaves it, drawn here without a browser: footage in colour patches,
    a half transparent red panel behind the person on the right half, and a blue one in front at the bottom."""
    run = tmp_path_factory.mktemp("finished") / "tour"
    work = run / "work"
    for sub in ("frames", "matte", "layers/back", "layers/front", "out"):
        (work / sub).mkdir(parents=True)
    footage, matte = _patches(), Image.new("L", (W, H), 0)
    matte.paste(255, (W // 2, 0, W, H))
    back, front = (Image.new("RGBA", (W, H), (0, 0, 0, 0)) for _ in range(2))
    back.paste((220, 40, 40, 128), (0, 0, W, 60))
    front.paste((40, 70, 170, 255), (0, 120, W, H))
    shot, _ = core.deliver(footage, back, front, matte, {}, 0.0, [], None)
    for i in range(1, N + 1):
        for sub, img in (("frames", footage), ("matte", matte), ("layers/back", back), ("layers/front", front), ("out", shot)):
            img.save(work / sub / f"{i:05d}.png")
    tone = ["-f", "lavfi", "-i", f"sine=440:r=48000:d={N / 25}", "-ac", "2"]
    _ff("-framerate", 25, "-i", core.numbered(work / "frames"), *tone, "-vf", TO_709, "-c:a", "aac", work / "base.mp4")
    for name in ("sfx.wav", "music.wav"):
        _ff(*tone, work / name)
    shutil.copy(work / "base.mp4", run / "raw_window.mp4")
    _ff("-framerate", 25, "-i", core.numbered(work / "out"), *tone, "-vf", TO_709, "-crf", 8, run / "out_r0.mp4")
    plan = _json(run / "plan_r0.json", {"fps": 25, "duration": N / 25, "size": [W, H], "elements": [], "transitions": [{"kind": "whip", "t": 0.1, "dur": 0.0001}]})
    _json(run / "cut_plan.json", {"keep": [[0.0, 0.12], [0.12, 0.24]]})
    receipt = {"plan_sha256": build._sha(plan), "output_sha256": build._sha(run / "out_r0.mp4"), "status": "OFFLINE_VERIFIED", "gates": {"face_clear": "PASS"}, "music": {"gain_db": -20.0}, "sfx_gain": 0.1}
    _json(run / "receipt_r0.json", receipt)
    _json(run / "autoedit_receipt.json", {"rounds": [{"round": 0}], "plan": str(plan)})
    return run


@pytest.fixture
def run(finished: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    helper = resolve_handoff.HELPER.read_text(encoding="utf-8")
    # Resolve starts the script without our settings, so another EYECANNDY_HOME must not move the pointer.
    ours = subprocess.run([sys.executable, "-c", "from eyecanndy import resolve_handoff; print(resolve_handoff.POINTER)"], env={**os.environ, "EYECANNDY_HOME": str(home)}, capture_output=True, text=True, check=True).stdout.strip()
    assert ours == str(Path(re.search(r'expanduser\("(.+?)"\)', helper)[1]).expanduser()), "the script inside Resolve looks for the pointer there"
    monkeypatch.setattr(resolve_handoff, "POINTER", home / "resolve-current-job.json")
    monkeypatch.setattr(station, "CONFIG", home / "local.json")
    monkeypatch.setattr(station, "resolve_paths", lambda: {"scripts_menu": str(home / "menu"), "app": str(home / "resolve"), "modules": ""})
    return Path(shutil.copytree(finished, tmp_path / "tour"))


def _change(path: Path, **values: object) -> None:
    _json(path, {**json.loads(path.read_text(encoding="utf-8")), **values})


def _resolve(capsys: pytest.CaptureFixture, *args: object) -> tuple[int, dict, str]:
    capsys.readouterr()
    code = cli.main(["resolve", *map(str, args)])
    out, err = capsys.readouterr()
    return code, json.loads(out) if out else {}, err


def _shown(video: Path, pix: str = "rgb24") -> np.ndarray:
    """The first picture as a program shows it that reads the colour tags of the file."""
    info = media.probe(video)
    vf = f"scale=in_color_matrix={info.matrix}:in_range=tv:out_range=pc:{core.EXACT_COLOURS},format={pix}"
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-vf", vf, "-frames:v", "1", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(info.height, info.width, -1).astype(int)


def test_the_export_holds_everything_and_says_how_to_go_on(run: Path, capsys: pytest.CaptureFixture) -> None:
    code, said, err = _resolve(capsys, run)
    assert (code, err) == (0, "")
    out = run / "resolve"
    assert {p.name for p in out.iterdir()} == {
        *LAYER_FILES, "a1_speech.wav", "a2_sfx.wav", "a3_music.wav", "cut.edl", "cut.fcpxml", "cut.otio", "job.json", "Eyecanndy Reel Setup.py",
    }  # fmt: skip
    assert said["status"] == "OFFLINE_VERIFIED" and said["layers_match_master"] is True and said["layers_vs_master_mean_diff"] <= 1
    assert said["folder"] == str(out) and said["timeline_files"] == ["cut.edl", "cut.fcpxml", "cut.otio"] and said["warnings"] == []
    assert said["resolve_found"] is False and "--install" in said["next"] and "Workspace > Scripts" in said["next"]
    rows, _ = _edl(out / "cut.edl", Fraction(25))
    assert rows == [(0, 3, 0, 3), (3, 6, 3, 6)]
    job = json.loads((out / "job.json").read_text(encoding="utf-8"))
    assert [v["file"] for v in job["video"]] == LAYER_FILES and job["frames"] == N and job["fps"] == 25
    assert job["deliver"] == "eyecanndy resolve deliver RENDER.mov FINAL.mp4 --size 320x180"

    code, said, _ = _resolve(capsys, run, "--install")
    menu = Path(said["script"])
    assert code == 0 and menu.is_file() and "--install" not in said["next"]
    assert json.loads(Path(said["pointer"]).read_text(encoding="utf-8")) == {"job": str(out / "job.json")}


def test_every_exported_layer_keeps_its_colours(run: Path) -> None:
    resolve_handoff.handoff(run)
    out = run / "resolve"
    for name in LAYER_FILES:
        info = media.probe(out / name)
        assert (info.color_space, info.color_primaries, info.color_transfer) == ("bt709", "bt709", "bt709"), name
        assert info.fps == 25 and (info.width, info.height) == (W, H)
    middle = [i * STEP + STEP // 2 for i in range(len(PATCHES))]
    footage = _shown(out / "v1_footage.mov")
    assert np.abs(footage[90, middle] - np.array(PATCHES)).max() <= 4
    wanted = np.asarray(Image.open(run / "work" / "out" / "00001.png").convert("RGB")).astype(int)
    master = _shown(out / "v5_master.mov")
    for y in (30, 90, 150):
        assert np.abs(master[y, middle] - wanted[y, middle]).max() <= 5
    assert np.abs(_shown(out / "v2_back.mov", "rgba")[30, 100] - (220, 40, 40, 128)).max() <= 2
    assert _shown(out / "v2_back.mov", "rgba")[90, 100, 3] == 0
    person = _shown(out / "v3_person.mov", "rgba")
    assert person[90, middle[0], 3] == 0 and person[90, middle[-1], 3] == 255
    assert np.abs(person[90, middle[-1], :3] - PATCHES[-1]).max() <= 2
    assert np.abs(_shown(out / "v4_front.mov", "rgba")[150, 100] - (40, 70, 170, 255)).max() <= 2


def test_nothing_of_yours_is_deleted_or_replaced(run: Path, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    project = tmp_path / "project"
    (project / "frames").mkdir(parents=True)
    (project / "frames" / "00001.png").write_text("mine", encoding="utf-8")
    assert _resolve(capsys, run, "--out", project)[0] == 0
    assert (project / "frames" / "00001.png").read_text(encoding="utf-8") == "mine"
    assert _resolve(capsys, run, "--out", project)[0] == 0, "an earlier export may be replaced"

    before = sorted(p.name for p in (run / "work" / "frames").iterdir())
    assert _resolve(capsys, run, "--out", run / "work")[0] == 0
    assert sorted(p.name for p in (run / "work" / "frames").iterdir()) == before

    other = tmp_path / "other"
    other.mkdir()
    (other / "cut.edl").write_text("mine", encoding="utf-8")
    code, _, err = _resolve(capsys, run, "--out", other)
    assert code == 2 and "cut.edl" in err and "another folder" in err
    assert [(p.name, p.read_text(encoding="utf-8")) for p in other.iterdir()] == [("cut.edl", "mine")]


def test_a_failed_export_leaves_the_earlier_one_and_no_frames(run: Path, capsys: pytest.CaptureFixture) -> None:
    assert _resolve(capsys, run)[0] == 0
    before = {p.name: p.stat().st_mtime_ns for p in (run / "resolve").iterdir()}
    (run / "work" / "sfx.wav").write_text("broken", encoding="utf-8")
    code, _, err = _resolve(capsys, run)
    assert code == 2 and err.count("\n") == 1 and "effects" in err
    assert {p.name: p.stat().st_mtime_ns for p in (run / "resolve").iterdir()} == before


@pytest.mark.parametrize("bad", ["1dB,ametadata=print:file=stolen.txt", True, None, math.nan, 1e9, [3]])
def test_a_number_from_the_receipt_is_a_number_or_nothing_starts(run: Path, capsys: pytest.CaptureFixture, bad: object) -> None:
    good = json.loads((run / "receipt_r0.json").read_text(encoding="utf-8"))
    for values, name in (({"music": {"gain_db": bad}}, "music.gain_db"), ({"sfx_gain": bad}, "sfx_gain")):
        _json(run / "receipt_r0.json", {**good, **values})
        code, _, err = _resolve(capsys, run)
        assert code == 2 and err.count("\n") == 1 and name in err and "receipt_r0.json" in err
        assert not (run / "resolve").exists()


def test_plan_values_are_checked_too(run: Path, capsys: pytest.CaptureFixture) -> None:
    good = json.loads((run / "plan_r0.json").read_text(encoding="utf-8"))
    for values, name in (({"fps": "25"}, "fps"), ({"fps": 0}, "fps"), ({"duration": -1}, "duration"), ({"size": [320, "180"]}, "size"), ({"size": 5}, "size")):
        plan = _json(run / "plan_r0.json", {**good, **values})
        _change(run / "receipt_r0.json", plan_sha256=build._sha(plan))
        code, _, err = _resolve(capsys, run)
        assert code == 2 and err.count("\n") == 1 and name in err and "plan_r0.json" in err


def test_the_sound_effects_are_as_loud_as_in_the_finished_video(run: Path) -> None:
    def level() -> float:
        resolve_handoff.handoff(run)
        cmd = ["ffmpeg", "-i", str(run / "resolve" / "a2_sfx.wav"), "-af", "volumedetect", "-f", "null", "-"]
        return float(re.search(r"mean_volume: (\S+)", subprocess.run(cmd, capture_output=True, text=True, check=True).stderr)[1])

    quiet = level()
    _change(run / "receipt_r0.json", sfx_gain=0.4)
    assert level() - quiet == pytest.approx(12, abs=0.3)


def test_a_build_that_did_not_pass_is_exported_with_a_warning(run: Path, capsys: pytest.CaptureFixture) -> None:
    _change(run / "receipt_r0.json", status="FAIL", gates={"face_clear": "FAIL", "sync_ok": "PASS"})
    code, said, _ = _resolve(capsys, run)
    assert code == 1 and (run / "resolve" / "v4_front.mov").is_file()
    assert len(said["warnings"]) == 1 and "face_clear" in said["warnings"][0] and "sync_ok" not in said["warnings"][0]


def test_the_finished_video_is_found_under_any_name(run: Path, capsys: pytest.CaptureFixture) -> None:
    (run / "out_r0.mp4").rename(run / "my tour.mp4")
    code, said, _ = _resolve(capsys, run)
    assert code == 0 and said["warnings"] == []
    (run / "my tour.mp4").unlink()
    code, said, _ = _resolve(capsys, run, "--out", run / "second")
    assert code == 1 and "finished video" in said["warnings"][0] and not (run / "second" / "v5_master.mov").exists()


def test_without_the_cut_the_layers_are_exported_and_it_says_so(run: Path, capsys: pytest.CaptureFixture) -> None:
    for spoil in (lambda: _json(run / "cut_plan.json", {"keep": ["x"]}), (run / "cut_plan.json").unlink):
        spoil()
        code, said, _ = _resolve(capsys, run)
        assert code == 0 and said["timeline_files"] == [] and "EDL" in said["warnings"][0]


def test_a_missing_step_is_named_in_one_line(run: Path, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    def refused(where: Path) -> str:
        code, said, err = _resolve(capsys, where)
        assert (code, said) == (2, {}) and err.count("\n") == 1 and err.startswith("eyecanndy resolve: ")
        return err

    assert "nowhere" in refused(tmp_path / "nowhere")
    (tmp_path / "empty").mkdir()
    assert "eyecanndy autoedit" in refused(tmp_path / "empty")
    shutil.rmtree(run / "work" / "layers" / "front")
    assert "eyecanndy build" in refused(run)
    _change(run / "receipt_r0.json", plan_errors=["stills approval status is 'pending'"])
    assert "approval status is 'pending'" in refused(run)
    (run / "plan_r0.json").write_text('{"fps": 25}', encoding="utf-8")
    assert "eyecanndy build" in refused(run)
    (run / "receipt_r0.json").unlink()
    _json(run / "autoedit_receipt.json", {"status": "STILLS_READY", "plan": str(run / "plan_r0.json")})
    assert "eyecanndy build" in refused(run) and "approval.html" in refused(run)
    (run / "autoedit_receipt.json").write_text("{", encoding="utf-8")
    assert "autoedit_receipt.json" in refused(run)


def test_a_landscape_render_is_delivered_with_its_colours(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    _patches().save(tmp_path / "patches.png")
    shake = "scale=out_color_matrix=bt709:out_range=tv,format=yuv422p,noise=alls=6:allf=t"
    render = tmp_path / "my render.mov"
    _ff("-loop", 1, "-framerate", 25, "-i", tmp_path / "patches.png", "-f", "lavfi", "-i", "sine=440:r=48000:d=2", "-ac", 2, "-t", 2,
        "-vf", f"{shake},{media.BT709}", "-c:v", "dnxhd", "-profile:v", "dnxhr_hq", "-c:a", "pcm_s16le", render)  # fmt: skip
    code = cli.main(["resolve", "deliver", str(render), str(tmp_path / "final.mp4"), "--size", "320x180"])
    said = json.loads(capsys.readouterr().out)
    assert code == 0 and said["warnings"] == [] and set(said["gates"].values()) == {True}
    info = media.probe(tmp_path / "final.mp4")
    assert (info.codec, info.pix_fmt, info.color_space, info.color_transfer) == ("h264", "yuv420p", "bt709", "bt709")
    middle = [i * STEP + STEP // 2 for i in range(len(PATCHES))]
    assert np.abs(np.median(_shown(tmp_path / "final.mp4")[20:160], axis=0)[middle] - np.array(PATCHES)).max() <= 5

    code = cli.main(["resolve", "deliver", str(render), str(tmp_path / "final.mp4")])
    said = json.loads(capsys.readouterr().out)
    assert code == 1 and said["gates"]["h264_dims"] is False and "--size 320x180" in said["warnings"][0]


def test_deliver_says_what_is_wrong_with_the_render(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    silent = _clip(tmp_path / "silent.mp4")
    code = cli.main(["resolve", "deliver", str(silent), str(tmp_path / "final.mp4"), "--size", "320x180"])
    said = json.loads(capsys.readouterr().out)
    assert code == 1 and said["gates"]["h264_dims"] and not said["gates"]["loudness_in_band"] and "no sound" in said["warnings"][0]
    before = silent.read_bytes()
    for args, word in (([silent, silent], "new video file"), ([silent, tmp_path / "final"], "new video file"), ([tmp_path / "x.mov", tmp_path / "y.mp4"], "not found"), ([silent, tmp_path / "y.mp4", "--size", "big"], "--size")):
        assert cli.main(["resolve", "deliver", *map(str, args)]) == 2
        err = capsys.readouterr().err
        assert err.count("\n") == 1 and word in err
    assert silent.read_bytes() == before


# ---- the script in Resolve's menu ----


class _Resolve:
    """Stands in for every object of Resolve's scripting interface. `refuse` names the settings it does not accept."""

    def __init__(self, refuse: tuple[str, ...] = (), current: dict | None = None, existing: bool = False, timeline: bool = True, straight: bool = True) -> None:
        self.refuse, self.settings, self.existing, self.timeline, self.straight = refuse, dict(current or {}), existing, timeline, straight
        self.asked: dict[str, str] = {}
        self.render: dict = {}
        self.tracks = {"video": 1, "audio": 1}
        self.saved = self.made_timeline = False

    def __getattr__(self, name: str):  # every other call answers yes
        if name.startswith("Get") and name in ("GetProjectManager", "GetMediaPool"):
            return lambda *a: self
        return lambda *a: True

    def GetProductName(self) -> str:
        return "DaVinci Resolve"

    def GetVersionString(self) -> str:
        return "20.0"

    def LoadProject(self, name: str):
        return self if self.existing else None

    def CreateProject(self, name: str):
        return self

    def SetSetting(self, key: str, value: str) -> bool:
        self.asked[key] = value
        if key in self.refuse:
            return False
        self.settings[key] = value
        return True

    def GetSetting(self, key: str) -> str:
        return self.settings.get(key, "")

    def ImportMedia(self, paths: list[str]) -> list:
        return [_Item(p, self.straight) for p in paths]

    def CreateEmptyTimeline(self, name: str):
        self.made_timeline = self.timeline
        return self if self.timeline else None

    def GetTrackCount(self, kind: str) -> int:
        return self.tracks[kind]

    def AddTrack(self, kind: str, *a: object) -> bool:
        self.tracks[kind] += 1
        return True

    def GetStartFrame(self) -> int:
        return 0

    def GetRenderFormats(self) -> dict:
        return {"MP4": "mp4"}

    def GetRenderCodecs(self, ext: str) -> dict:
        return {"H.264": "H264"}

    def SetRenderSettings(self, values: dict) -> bool:
        self.render = values
        return True

    def SaveProject(self) -> bool:
        self.saved = True
        return True


class _Item:
    def __init__(self, path: str, straight: bool) -> None:
        self.path, self.straight = path, straight

    def GetClipProperty(self, key: str) -> str:
        return self.path

    def SetClipProperty(self, key: str, value: str) -> bool:
        return self.straight


def _menu_script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, resolve: object, **job: object) -> tuple[dict, dict]:
    script = runpy.run_path(str(resolve_handoff.HELPER))
    base = {
        "project": "Eyecanndy tour", "timeline": "AI Edit plan_r0", "width": 1080, "height": 1920, "fps": 30, "frames": 60, "dir": str(tmp_path),
        "video": [{"track": 1, "file": "v1_footage.mov", "name": "Footage"}, {"track": 2, "file": "v2_back.mov", "name": "Back"}], "alpha_files": ["v2_back.mov"],
        "audio": [{"track": 1, "file": "a1_speech.wav", "name": "Speech"}], "master_track_off": False, "markers": [{"frame": 3, "color": "Blue", "name": "Cut"}],
        "render": {"format": "mp4", "codec": "H264", "prefer": [["mp4", "H264"]], "target_dir": str(tmp_path / "render"), "name": "x"},
    }  # fmt: skip
    path = _json(tmp_path / "job.json", {**base, **job})
    monkeypatch.setitem(script["get_resolve"].__globals__, "resolve", resolve)
    report = script["main"]([str(path)])
    return report, json.loads((tmp_path / "resolve_report.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("fps", "text"),
    [(24000 / 1001, "23.976"), (23.976, "23.976"), (24, "24"), (25.0, "25"), (30000 / 1001, "29.97"), (30.0, "30"), (50, "50"), (59.94005994, "59.94"), (60.0, "60")],
)
def test_the_script_names_the_rate_as_resolve_does(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fps: float, text: str) -> None:
    resolve = _Resolve()
    report, written = _menu_script(tmp_path, monkeypatch, resolve, fps=fps)
    assert resolve.asked["timelineFrameRate"] == resolve.asked["timelinePlaybackFrameRate"] == text
    assert resolve.asked["timelineResolutionWidth"] == "1080" and resolve.asked["timelineResolutionHeight"] == "1920"
    assert resolve.render["FrameRate"] == float(text)
    assert report["status"] == written["status"] == "DONE" and resolve.saved and report["problems"] == []


@pytest.mark.parametrize(("key", "word"), [("timelineFrameRate", "29.97"), ("timelineResolutionWidth", "1080x1920"), ("timelineResolutionHeight", "1080x1920")])
def test_the_script_stops_when_resolve_refuses_the_rate_or_the_size(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, key: str, word: str) -> None:
    resolve = _Resolve(refuse=(key,), current={key: "24"}, existing=True)
    report, written = _menu_script(tmp_path, monkeypatch, resolve, fps=30000 / 1001)
    assert report["status"].startswith("FAILED") and word in report["status"] and "Eyecanndy tour" in report["status"]
    assert written["status"] == report["status"] and report["status"] in capsys.readouterr().out
    assert not resolve.made_timeline and not resolve.saved


def test_a_project_that_already_has_the_right_settings_goes_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve refuses to set the rate once a project has a timeline, also when the value is the same."""
    resolve = _Resolve(refuse=("timelineFrameRate",), current={"timelineFrameRate": 29.97}, existing=True)
    assert _menu_script(tmp_path, monkeypatch, resolve, fps=30000 / 1001)[0]["status"] == "DONE"


def test_the_script_names_what_is_left_to_do_by_hand(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    report, _ = _menu_script(tmp_path, monkeypatch, _Resolve(refuse=("timelinePlaybackFrameRate",), straight=False))
    assert report["status"] == "PARTIAL" and len(report["problems"]) == 2
    assert "playback" in report["problems"][0].lower() and "v2_back.mov" in report["problems"][1] and "Straight" in report["problems"][1]
    report, _ = _menu_script(tmp_path, monkeypatch, _Resolve(timeline=False))
    assert report["status"].startswith("FAILED") and "AI Edit plan_r0" in report["status"]


def test_without_an_export_or_without_resolve_the_script_says_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    script = runpy.run_path(str(resolve_handoff.HELPER))
    assert script["main"]([])["status"].startswith("FAILED") and "eyecanndy resolve RUN --install" in capsys.readouterr().out
    assert _menu_script(tmp_path, monkeypatch, None)[0]["status"].startswith("FAILED")
