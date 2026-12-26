"""What prep, stills and build accept, what they refuse in one line, and which files they never touch."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from eyecanndy import __main__ as cli
from eyecanndy import build, core, still
from eyecanndy.errors import UserError
from eyecanndy.prep import prep

FPS, N, W, H = 30, 6, 320, 180
PLAN = {
    "fps": FPS,
    "duration": N / FPS,
    "size": [W, H],
    "camera": {"overscan": 1.0},
    "elements": [{"id": "w0", "type": "word", "layer": "front", "text": "Hello", "size": 40, "x": W // 2, "y": H // 2, "t_in": 0.0, "t_out": N / FPS, "preset": "popIn"}],
    "qa": {"face_rows": [H // 5, H // 2], "safe": [0, 0, W, H]},
}


@pytest.fixture(scope="module")
def clip(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("clip") / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={W}x{H}:r={FPS}:d=1", "-f", "lavfi", "-i", "sine=d=1", "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )
    return path


@pytest.fixture(scope="module")
def prepared(clip: Path, tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("prepared")
    prep(str(clip), folder / "work", 0.0, N / FPS, f"{W}x{H}", None, None, fps=FPS, broll=True)
    (folder / "plan.json").write_text(json.dumps(PLAN), encoding="utf-8")
    return folder


@pytest.fixture
def job(prepared: Path, tmp_path: Path) -> Path:
    """A folder with work/ and plan.json that a test may change."""
    return shutil.copytree(prepared, tmp_path / "job")


def _write_plan(job: Path, **change) -> Path:
    path = job / "plan.json"
    path.write_text(json.dumps({**PLAN, **change}), encoding="utf-8")
    return path


def _picture(path: Path) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (4, 4), (200, 0, 0)).save(path)
    return path.read_bytes()


# --- files that are not ours -------------------------------------------------------------------


def test_pictures_the_program_did_not_make_survive(clip: Path, tmp_path: Path) -> None:
    work = tmp_path / "work"
    own = {name: _picture(work / name) for name in ("frames/holiday.png", "matte/notes.png", "frames/._00001.png", "out/cover.png", "layers/back/logo.png")}
    _picture(work / "frames/00099.png")  # left over from a longer clip
    prep(str(clip), work, 0.0, N / FPS, f"{W}x{H}", None, None, fps=FPS, broll=True)
    rec = build.build(work, _write_plan(tmp_path), tmp_path / "out.mp4")
    assert rec["frames_expected"] == rec["frames_in_file"] == N
    assert {name: (work / name).read_bytes() for name in own} == own


@pytest.mark.parametrize("name", ["frames", "matte", "base.mp4", "words.json", "prep_receipt.json"])
def test_prep_does_not_write_through_a_link_that_leaves_the_work_folder(clip: Path, tmp_path: Path, name: str) -> None:
    outside, work = tmp_path / "outside", tmp_path / "work"
    kept = _picture(outside / "00001.png")
    work.mkdir()
    (work / name).symlink_to(outside if "." not in name else outside / "00001.png", target_is_directory="." not in name)
    with pytest.raises(UserError, match="link"):
        prep(str(clip), work, 0.0, N / FPS, f"{W}x{H}", None, None, fps=FPS, broll=True)
    assert [p.name for p in outside.iterdir()] == ["00001.png"] and (outside / "00001.png").read_bytes() == kept


@pytest.mark.parametrize("name", ["out", "layers", "plan_runtime.json", "sfx.wav"])
def test_build_does_not_write_through_a_link_that_leaves_the_work_folder(job: Path, tmp_path: Path, name: str) -> None:
    outside = tmp_path / "outside"
    kept = _picture(outside / "00001.png")
    _picture(outside / "back" / "00001.png")
    (job / "work" / name).symlink_to(outside if "." not in name else outside / "00001.png", target_is_directory="." not in name)
    with pytest.raises(UserError, match="link"):
        build.build(job / "work", job / "plan.json", tmp_path / "out.mp4")
    assert (outside / "00001.png").read_bytes() == kept and (outside / "back" / "00001.png").read_bytes() == kept


def test_stills_do_not_write_through_a_link_that_leaves_the_work_folder(job: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    kept = _picture(outside / "back" / "00001.png")
    (job / "work" / "still_layers").symlink_to(outside, target_is_directory=True)
    with pytest.raises(UserError, match="link"):
        still.still(job / "work", job / "plan.json", 0.1, tmp_path / "a.png")
    assert (outside / "back" / "00001.png").read_bytes() == kept


def test_the_work_folder_itself_may_be_a_link(job: Path, tmp_path: Path) -> None:
    (tmp_path / "linked").symlink_to(job / "work", target_is_directory=True)
    rec = build.build(tmp_path / "linked", job / "plan.json", tmp_path / "out.mp4")
    assert rec["frames_in_file"] == N


# --- prep: what the clip and the numbers must look like ----------------------------------------


@pytest.mark.parametrize("size", ["1080", "1080x", "0x1920", "-2x10", "1080.5x1920", "axb", "321x180"])
def test_prep_refuses_a_size_it_cannot_make(clip: Path, tmp_path: Path, size: str) -> None:
    with pytest.raises(UserError, match="size"):
        prep(str(clip), tmp_path / "work", 0.0, 0.2, size, None, None, broll=True)
    assert not (tmp_path / "work").exists()


@pytest.mark.parametrize(("start", "end"), [(0.5, 0.5), (0.6, 0.2), (-1.0, 0.5), (float("nan"), 0.5), (5.0, 6.0)])
def test_prep_refuses_a_range_without_pictures(clip: Path, tmp_path: Path, start: float, end: float) -> None:
    with pytest.raises(UserError, match="start|end"):
        prep(str(clip), tmp_path / "work", start, end, f"{W}x{H}", None, None, broll=True)


@pytest.mark.parametrize("fps", [0, -30, float("nan"), float("inf")])
def test_prep_refuses_a_frame_rate_that_is_no_rate(clip: Path, tmp_path: Path, fps: float) -> None:
    with pytest.raises(UserError, match="fps"):
        prep(str(clip), tmp_path / "work", 0.0, 0.2, f"{W}x{H}", None, None, fps=fps, broll=True)


def test_prep_leaves_nothing_of_an_earlier_clip(clip: Path, tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    (work / "faces.json").write_text('{"frames": [[]]}', encoding="utf-8")
    prep(str(clip), work, 0.0, N / FPS, f"{W}x{H}", None, None, fps=FPS, broll=True)
    assert not (work / "faces.json").exists() and len(core.frame_files(work / "frames")) == N


# --- build and stills: everything they need is checked before the first frame --------------------


def _refusal(capsys, *argv: object) -> str:
    """Run a command that cannot start. It must say why in one line and return 2."""
    capsys.readouterr()
    code = cli.main([str(a) for a in argv])
    out, err = capsys.readouterr()
    assert (code, out, err.count("\n")) == (2, "", 1), (code, out, err)
    assert "Traceback" not in err and "EYECANNDY_DEBUG" not in err
    return err


@pytest.mark.parametrize("command", ["build", "stills"])
def test_a_missing_piece_is_named_with_the_command_that_makes_it(job: Path, tmp_path: Path, capsys, command: str) -> None:
    work, plan, out = job / "work", job / "plan.json", tmp_path / ("a.mp4" if command == "build" else "a.png")

    err = _refusal(capsys, command, tmp_path / "nowhere", plan, out)
    assert "nowhere" in err and "autoedit" in err
    err = _refusal(capsys, command, job, plan, out)  # the folder above it
    assert str(work) in err
    err = _refusal(capsys, command, work, job / "no_plan.json", out)
    assert "no_plan.json" in err and "autoedit" in err

    (job / "broken.json").write_text('{"fps": 30,', encoding="utf-8")
    err = _refusal(capsys, command, work, job / "broken.json", out)
    assert "broken.json" in err and "JSON" in err and "line 1" in err

    (work / "words.json").write_text('[{"w": "Hi"}]', encoding="utf-8")
    err = _refusal(capsys, command, work, plan, out)
    assert "words.json" in err and "t0" in err
    for frame in (work / "frames").iterdir():
        frame.unlink()
    err = _refusal(capsys, command, work, plan, out)
    assert "frames" in err and "autoedit" in err
    assert not out.exists()


def test_build_needs_the_word_timings(job: Path, tmp_path: Path, capsys) -> None:
    (job / "work" / "words.json").unlink()
    err = _refusal(capsys, "build", job / "work", job / "plan.json", tmp_path / "a.mp4")
    assert "words.json" in err and "autoedit" in err


@pytest.mark.parametrize("command", ["build", "stills"])
def test_without_node_the_first_line_says_so(job: Path, tmp_path: Path, capsys, monkeypatch, command: str) -> None:
    tools = tmp_path / "bin"
    tools.mkdir()
    for tool in ("ffmpeg", "ffprobe"):
        (tools / tool).symlink_to(shutil.which(tool))
    monkeypatch.setenv("PATH", str(tools))
    argv = ["build", job / "work", job / "plan.json", tmp_path / "a.mp4"] if command == "build" else ["stills", job / "work", job / "plan.json", tmp_path / "a.png", "--times=0.1"]
    err = _refusal(capsys, *argv)
    assert "node not found" in err and "Install" in err


@pytest.mark.parametrize("name", ["finished", "finished.json", "finished.gif", "."])
def test_build_wants_the_name_of_a_video_file(job: Path, tmp_path: Path, capsys, name: str) -> None:
    err = _refusal(capsys, "build", job / "work", job / "plan.json", tmp_path / name)
    assert ".mp4" in err


def test_build_does_not_overwrite_the_prepared_clip(job: Path, capsys) -> None:
    base = job / "work" / "base.mp4"
    before = base.read_bytes()
    err = _refusal(capsys, "build", job / "work", job / "plan.json", base)
    assert "base.mp4" in err and base.read_bytes() == before


# --- stills: times and names ---------------------------------------------------------------------


def test_stills_write_into_a_folder_or_to_the_png_that_was_named(job: Path, tmp_path: Path) -> None:
    work, plan = job / "work", job / "plan.json"
    assert still.still(work, plan, 0.11, tmp_path / "one") == tmp_path / "one" / "still_01_0.10s.png"  # the nearest frame is at 0.10 s
    assert still.still(work, plan, 0.1, tmp_path / "deep" / "one.png") == tmp_path / "deep" / "one.png"
    assert [p.name for p in still.still_batch(work, plan, [0.0, 0.19], tmp_path / "two")] == ["still_01_0.00s.png", "still_02_0.17s.png"]
    assert (tmp_path / "one" / "still_01_0.10s.png").read_bytes() == (tmp_path / "deep" / "one.png").read_bytes()


@pytest.mark.parametrize(
    ("times", "out", "says"),
    [("99", "a.png", "0.20 s"), ("-1", "a.png", "0.20 s"), ("0.2", "a.png", "0.20 s"), ("nan", "a.png", "0.20 s"), ("abc", "a.png", "abc"), ("", "a.png", "times"), ("0,0.1", "a.png", "folder")],
)
def test_stills_refuse_times_and_names_that_make_no_sense(job: Path, tmp_path: Path, capsys, times: str, out: str, says: str) -> None:
    assert says in _refusal(capsys, "stills", job / "work", job / "plan.json", tmp_path / out, f"--times={times}")
    assert not (tmp_path / out).exists()


# --- plans: the same rules for stills and build ---------------------------------------------------

BAD_PLANS = {
    "markup_for_a_number": ({"elements": [{"id": "h", "type": "halo", "layer": "back", "radius": '9"><script>1</script>', "t_in": 0, "t_out": 0.2, "preset": "draw"}]}, "radius"),
    "not_a_number": ({"elements": [{**PLAN["elements"][0], "size": float("nan")}]}, "NaN"),
    "endless": ({"elements": [{**PLAN["elements"][0], "x": float("inf")}]}, "Infinity"),
    "huge": ({"elements": [{**PLAN["elements"][0], "x": 10**400}]}, "x"),
    "fps_true": ({"fps": True}, "fps"),
    "follow": ({"elements": [{**PLAN["elements"][0], "follow": True}]}, "follow"),
    "cue_time": ({"sfx": [{"kind": "pop", "t": "0.1"}]}, "sfx"),
    "cue_before_the_start": ({"sfx": [{"kind": "pop", "t": -0.1}]}, "sfx"),
    "cue_gain": ({"sfx": [{"kind": "pop", "t": 0.1, "gain": "loud"}]}, "sfx"),
    "cue_pan": ({"sfx": [{"kind": "pop", "t": 0.1, "pan": 3}]}, "sfx"),
    "camera_zoom": ({"camera": {"zoom": [["0", 1.0]]}}, "camera"),
    "camera_flat": ({"camera": {"overscan": 0}}, "camera"),
    "camera_ease": ({"camera": {"zoom": [[0, 1.0], [0.1, 1.1, "bounce"]]}}, "camera"),
    "camera_shake": ({"camera": {"shake": [{"t": 0.1}]}}, "camera"),
    "grade": ({"grade": {"contrast": "high"}}, "grade"),
    "odd_size": ({"size": [W + 1, H]}, "size"),
    "other_size": ({"size": [W * 2, H * 2]}, "320x180"),
    "missing_track": ({"music": {"src": "gone.mp3"}}, "gone.mp3"),
    "missing_picture": ({"elements": [{"id": "i", "type": "image", "layer": "front", "src": "gone.png", "w": 9, "h": 9, "t_in": 0, "t_out": 0.2, "preset": "popIn"}]}, "gone.png"),
    "warnings": ({"warnings": "careful"}, "warnings"),
}


@pytest.mark.parametrize("name", BAD_PLANS)
def test_stills_and_build_refuse_the_same_plans(job: Path, tmp_path: Path, capsys, name: str) -> None:
    change, says = BAD_PLANS[name]
    plan = _write_plan(job, **change)
    rec = build.build(job / "work", plan, tmp_path / "a.mp4")
    assert rec["status"] == "FAIL" and any(says in e for e in rec["plan_errors"]), rec["plan_errors"]
    assert says in _refusal(capsys, "stills", job / "work", plan, tmp_path / "a.png", "--times=0.1")
    assert not (tmp_path / "a.mp4").exists() and not (tmp_path / "a.png").exists()


def test_a_plan_that_only_uses_what_exists_passes() -> None:
    plan = {
        **PLAN,
        "camera": {"overscan": 1.03, "zoom": [[0, 1.0], [0.1, 1.08, "outCubic"]], "panx": [[0, -12.5]], "pany": [[0, 0]], "shake": [{"t": 0.1, "amp": 4, "decay": 6}, {"t": 0.15, "amp": 2.5}]},
        "sfx": [{"kind": "pop", "t": 0}, {"kind": "whoosh", "t": 0.1, "gain": 0.5, "pan": -1}],
        "grade": {"contrast": 1.08, "saturation": 1.15, "warmth": 0.035},
        "warnings": ["The brief has a line that was not understood."],
    }
    assert core.validate_plan(plan, N, 0) == []


def test_notes_from_the_plan_and_missing_receipts_reach_the_build_receipt(job: Path, tmp_path: Path) -> None:
    (job / "work" / "prep_receipt.json").unlink()
    rec = build.build(job / "work", _write_plan(job, warnings=["Two lines of the brief were not understood."]), tmp_path / "out.mp4")
    assert "Two lines of the brief were not understood." in rec["warnings"]
    assert any("prep_receipt.json" in w for w in rec["warnings"]) and rec["fps_checked_against_prep"] is False


def test_a_broken_music_file_stops_the_build_before_the_first_frame(job: Path, tmp_path: Path, capsys) -> None:
    (job / "song.mp3").write_bytes(b"this is not music")
    err = _refusal(capsys, "build", job / "work", _write_plan(job, music={"src": "song.mp3"}), tmp_path / "a.mp4")
    assert "song.mp3" in err and not (job / "work" / "layers").exists()


def test_no_program_gets_the_standard_input_of_the_caller() -> None:
    """A shell loop over a list of plans must keep its list: every program starts through the shared layer."""
    folder = Path(build.__file__).parent
    own = (folder / "build.py").read_text(encoding="utf-8").split("def music_track")[1]
    for text in (own, *((folder / f"{name}.py").read_text(encoding="utf-8") for name in ("still", "prep", "core"))):
        assert "subprocess." not in text


@pytest.mark.skipif(os.name == "nt", reason="needs links")
def test_a_picture_link_out_of_the_plan_folder_is_refused(job: Path, tmp_path: Path) -> None:
    _picture(tmp_path / "private.png")
    (job / "logo.png").symlink_to(tmp_path / "private.png")
    el = {"id": "i", "type": "image", "layer": "front", "src": "logo.png", "w": 9, "h": 9, "t_in": 0, "t_out": 0.2, "preset": "popIn"}
    with pytest.raises(UserError, match=r"logo\.png"):
        still.still(job / "work", _write_plan(job, elements=[el]), 0.1, tmp_path / "a.png")
