"""`eyecanndy compare`: a PASS must mean that everything was compared and that it looks the same."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from collections import namedtuple
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from eyecanndy import __main__ as cli
from eyecanndy import media, parity, preflight, qc

BOX = "drawbox=x=40:y=40:w=64:h=70:c=white:t=fill"


def _ff(*args: str | bytes | Path) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True, stdin=subprocess.DEVNULL)


def _clip(dst: Path, *, seconds: float = 1, size: str = "320x180", vf: str = "null", source: str = "testsrc2", extra: tuple = ()) -> Path:
    _ff(
        "-f", "lavfi", "-i", f"{source}{':' if '=' in source else '='}s={size}:r=30:d={seconds}",
        "-vf", vf, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", *extra, str(dst),
    )  # fmt: skip
    return dst


def _picture(dst: Path, colour: tuple, size: tuple[int, int] = (64, 36)) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA" if len(colour) == 4 else "RGB", size, colour).save(dst)
    return dst


def _run(capsys, *args: str | Path) -> tuple[int, str, str]:
    code = cli.main(["compare", *map(str, args)])
    out, err = capsys.readouterr()
    return code, out, err


@pytest.fixture(scope="module")
def clips(tmp_path_factory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("compare")
    return {
        "short": _clip(folder / "short.mp4", seconds=1),
        "long": _clip(folder / "long.mp4", seconds=2),
        "small": _clip(folder / "small.mp4", size="160x90"),
    }


def test_frames_of_an_earlier_run_are_never_compared(tmp_path: Path, clips: dict[str, Path], capsys) -> None:
    out = tmp_path / "out"
    own = _picture(out / "ref_frames" / "my logo.png", (1, 2, 3))
    photo = _picture(out / "ref_frames" / "00012345.png", (1, 2, 3))
    assert _run(capsys, "videos", clips["long"], clips["long"], "--out", out)[0] == 0
    for ref, cand in (("short", "long"), ("long", "short")):
        code, printed, _ = _run(capsys, "videos", clips[ref], clips[cand], "--out", out)
        res = json.loads(printed)
        assert (code, res["verdict"], res["count_match"]) == (1, "FAIL", False)
        assert {ref: res["frames_ref"], cand: res["frames_cand"]} == {"short": 4, "long": 8}
        said = " ".join(res["warnings"])
        assert all(fact in said for fact in ("4", "8", "1.0 s", "2.0 s")), said
    assert own.is_file() and photo.is_file()
    assert sorted(p.name for p in out.iterdir()) == ["cand_frames", "parity_sheet.png", "ref_frames"]


def test_the_frames_of_the_last_run_stay_when_the_new_one_cannot_be_read(tmp_path: Path, clips: dict[str, Path], capsys) -> None:
    out = tmp_path / "out"
    assert _run(capsys, "videos", clips["short"], clips["short"], "--out", out)[0] == 0
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"no video")
    assert _run(capsys, "videos", clips["short"], broken, "--out", out)[0] == 2
    assert len(list((out / "ref_frames").iterdir())) == 4


def test_another_picture_size_fails_and_is_named(tmp_path: Path, clips: dict[str, Path], capsys) -> None:
    code, printed, _ = _run(capsys, "videos", clips["short"], clips["small"], "--max-mae", "1")
    res = json.loads(printed)
    assert (code, res["verdict"], res["size_match"]) == (1, "FAIL", False)
    assert (res["size_ref"], res["size_cand"]) == ([320, 180], [160, 90])
    assert any("320x180" in w and "160x90" in w for w in res["warnings"])

    ref, cand = _picture(tmp_path / "r" / "1.png", (9, 9, 9)).parent, _picture(tmp_path / "c" / "1.png", (9, 9, 9), (32, 18)).parent
    assert parity.compare_frame_dirs(ref, cand)["verdict"] == "FAIL"


def test_a_small_missing_part_is_mentioned(tmp_path: Path, capsys) -> None:
    grey = "color=c=0x404040"
    ref, cand = _clip(tmp_path / "ref.mp4", source=grey, vf=BOX), _clip(tmp_path / "cand.mp4", source=grey)
    code, printed, _ = _run(capsys, "videos", ref, cand)
    res = json.loads(printed)
    assert (code, res["verdict"]) == (0, "PASS")  # the limit is an average over the whole picture
    assert any("frame 1" in w and "around x" in w and "--max-mae" in w for w in res["warnings"])
    assert res["worst_frames"][0]["worst_spot"] > 0.5

    again = _clip(tmp_path / "again.mp4", source=grey, vf=BOX, extra=("-crf", "36"))
    assert json.loads(_run(capsys, "videos", ref, again)[1])["warnings"] == []


def test_a_failed_comparison_says_where(tmp_path: Path) -> None:
    for k in (1, 2, 3):
        _picture(tmp_path / "r" / f"{k}.png", (0, 0, 0))
        _picture(tmp_path / "c" / f"{k}.png", (255, 255, 255) if k == 2 else (0, 0, 0))
    res = parity.compare_frame_dirs(tmp_path / "r", tmp_path / "c")
    assert res["verdict"] == "FAIL"
    assert any("frame 2" in w and "1.0" in w and "0.05" in w for w in res["warnings"])


def test_a_difference_between_videos_is_given_as_a_time(tmp_path: Path, capsys) -> None:
    grey = "color=c=0x404040"
    plain = _clip(tmp_path / "plain.mp4", source=grey)
    late = _clip(tmp_path / "late.mp4", source=grey, vf="drawbox=x=0:y=0:w=320:h=180:c=white:t=fill:enable='gte(t,0.7)'")
    res = json.loads(_run(capsys, "videos", plain, late)[1])
    assert any("frame 4 (0.75 s)" in w for w in res["warnings"]), res["warnings"]
    assert res["worst_frames"][0]["t"] == 0.75


@pytest.mark.filterwarnings("error")  # pictures of one colour are ordinary, for example in a fade
def test_numbers_in_file_names_are_read_as_numbers(tmp_path: Path) -> None:
    for k in range(1, 13):
        _picture(tmp_path / "plain" / f"f{k}.png", (k * 20, 0, 0))
        _picture(tmp_path / "padded" / f"f{k:03d}.png", (k * 20, 0, 0))
    res = parity.compare_frame_dirs(tmp_path / "plain", tmp_path / "padded")
    assert (res["verdict"], res["all_exact_match"], res["frames_compared"]) == ("PASS", True, 12)


def test_transparency_counts(tmp_path: Path) -> None:
    solid = _picture(tmp_path / "solid" / "1.png", (255, 255, 255, 255)).parent
    clear = _picture(tmp_path / "clear" / "1.png", (255, 255, 255, 0)).parent
    res = parity.compare_frame_dirs(solid, clear)
    assert (res["verdict"], res["exact_match_frames"]) == ("FAIL", 0)
    assert parity.compare_frame_dirs(clear, clear)["all_exact_match"] is True


def test_a_turned_clip_and_wide_pixels_are_compared_as_people_see_them(tmp_path: Path, clips: dict[str, Path], capsys) -> None:
    turned = tmp_path / "turned.mp4"
    _ff("-display_rotation", "90", "-i", clips["short"], "-c", "copy", turned)
    upright = _clip(tmp_path / "upright.mp4", vf="transpose=2")
    res = json.loads(_run(capsys, "videos", turned, upright)[1])
    assert (res["verdict"], res["size_ref"], res["size_cand"]) == ("PASS", [180, 320], [180, 320])

    narrow = _clip(tmp_path / "narrow.mp4", vf="scale=240:180,setsar=4/3")
    res = json.loads(_run(capsys, "videos", clips["short"], narrow)[1])
    assert (res["verdict"], res["size_cand"]) == ("PASS", [320, 180])


def test_an_hdr_clip_is_converted_and_said_so(tmp_path: Path, clips: dict[str, Path], capsys) -> None:
    hlg = "setparams=range=tv:color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc"
    hdr = _clip(tmp_path / "hdr.mp4", source="color=c=0x808080", vf=f"format=yuv420p10le,{hlg}", extra=("-pix_fmt", "yuv420p10le"))
    code, out, err = _run(capsys, "videos", clips["short"], hdr)
    if media.missing_filters(media.HDR_FILTERS):
        assert (code, out) == (2, "") and "hdr.mp4 is an HDR clip" in err
        return
    res = json.loads(out)
    assert any("hdr.mp4" in w and "HDR" in w for w in res["warnings"])


def test_a_file_that_is_cut_short_is_mentioned(tmp_path: Path, capsys) -> None:
    whole = _clip(tmp_path / "whole.mp4", extra=("-movflags", "+faststart"))
    data = whole.read_bytes()
    half = tmp_path / "half.mp4"
    half.write_bytes(data[: len(data) // 2])
    res = json.loads(_run(capsys, "videos", half, half)[1])
    assert any("half.mp4" in w and "cut short or damaged" in w for w in res["warnings"])


def test_each_problem_is_named_in_one_line(tmp_path: Path, clips: dict[str, Path], capsys) -> None:
    clip, frames = clips["short"], _picture(tmp_path / "frames" / "1.png", (9, 9, 9)).parent
    (tmp_path / "empty").mkdir()
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "1.png").write_text("no picture", encoding="utf-8")
    a_file = tmp_path / "a_file"
    a_file.write_text("x", encoding="utf-8")
    cases: list[tuple[tuple, str]] = [
        (("videos", clip, tmp_path / "none.mp4"), "file not found"),
        (("videos", clip, clip, "--fps", "0"), "--fps"),
        (("videos", clip, clip, "--fps", "nan"), "--fps"),
        (("videos", clip, clip, "--fps", "0.1"), "--fps"),
        (("videos", clip, clip, "--max-mae", "nan"), "--max-mae"),
        (("videos", clip, clip, "--out", a_file), "a_file"),
        (("dirs", frames, frames, "--max-mae", "-1"), "--max-mae"),
        (("dirs", frames, tmp_path / "none"), "folder not found"),
        (("dirs", frames, tmp_path / "empty"), "no pictures in"),
        (("dirs", frames, tmp_path / "bad"), "1.png"),
        (("dirs", frames, frames, "--sheet", tmp_path / "sheet.txt"), "sheet.txt"),
        (("dirs", frames, frames, "--sheet", frames / "1.png"), "--sheet"),
        (("dirs", frames, frames, "--sheet", a_file / "sheet.png"), "a_file"),
    ]
    for args, said in cases:
        code, out, err = _run(capsys, *args)
        assert (code, out) == (2, ""), args
        assert err.startswith("eyecanndy compare: ") and said in err, (args, err)
        assert len(err.splitlines()) == 1, (args, err)
        assert "Error" not in err, err


def test_a_disk_that_is_too_small_is_noticed_before_the_work(clips: dict[str, Path], monkeypatch, capsys) -> None:
    monkeypatch.setattr(shutil, "disk_usage", lambda _: namedtuple("usage", "total used free")(1, 1, 1000))
    code, _, err = _run(capsys, "videos", clips["short"], clips["short"])
    assert code == 2
    assert "free" in err and "--fps" in err


def test_strange_names_and_a_list_on_standard_input(tmp_path: Path, clips: dict[str, Path]) -> None:
    names = ["-dash.mp4", "12:30 tour.mp4", "plain.mp4"]
    for name in names:
        os.link(clips["short"], tmp_path / name)
    loop = f'while read -r f; do "{sys.executable}" -m eyecanndy compare videos -- "$f" "$f" | grep verdict; done'
    env = os.environ | {"PYTHONPATH": str(Path(qc.__file__).parents[1])}
    r = subprocess.run(["bash", "-c", loop], input="\n".join(names) + "\n", capture_output=True, encoding="utf-8", cwd=tmp_path, env=env, check=True)
    assert r.stdout.count('"PASS"') == 3, r.stdout + r.stderr


def test_the_drawing_check_refuses_what_it_cannot_compare(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(preflight, "require_renderer", lambda: pytest.fail("the browser was started for nothing"))
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"fps": 30, "duration": 2.0, "size": [320, 180], "elements": []}), encoding="utf-8")
    broken, other = tmp_path / "broken.json", tmp_path / "other.json"
    broken.write_text("{", encoding="utf-8")
    other.write_text("[]", encoding="utf-8")
    cases: list[tuple[tuple, str]] = [
        ((plan, tmp_path / "o", "--layers", ""), "back, front"),
        ((plan, tmp_path / "o", "--layers", "back,foo"), "foo"),
        ((plan, tmp_path / "o", "--at", "99"), "2 s"),
        ((plan, tmp_path / "o", "--at", "-1"), "2 s"),
        ((plan, tmp_path / "o", "--at", "nan"), "2 s"),
        ((tmp_path / "none.json", tmp_path / "o"), "none.json"),
        ((broken, tmp_path / "o"), "broken.json"),
        ((other, tmp_path / "o"), "other.json"),
    ]
    for args, said in cases:
        code, out, err = _run(capsys, "determinism", *args)
        assert (code, out) == (2, ""), args
        assert said in err and len(err.splitlines()) == 1, (args, err)


def test_the_drawing_check_says_when_nothing_was_drawn(tmp_path: Path, capsys) -> None:
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"fps": 30, "duration": 2.0, "size": [320, 180], "elements": []}), encoding="utf-8")
    code, out, err = _run(capsys, "determinism", plan, tmp_path / "o", "--layers", "front")
    assert code == 0, err
    res = json.loads(out)
    assert list(res["layers"]) == ["front"]
    assert any("0.5 s" in w and "--at" in w for w in res["warnings"])


def test_the_picture_sheet_shows_the_worst_frames(tmp_path: Path, capsys) -> None:
    for side in ("r", "c"):
        img = Image.new("RGB", (64, 36), (9, 9, 9))
        ImageDraw.Draw(img).rectangle((0, 0, 30, 30), fill=(250, 9, 9) if side == "r" else (9, 9, 250))
        (tmp_path / side).mkdir()
        img.save(tmp_path / side / "1.png")
    sheet = tmp_path / "new folder" / "sheet.png"
    assert _run(capsys, "dirs", tmp_path / "r", tmp_path / "c", "--sheet", sheet)[0] == 1
    with Image.open(sheet) as img:
        assert img.size[0] > 900


def test_every_option_has_a_help_text(monkeypatch, capsys) -> None:
    seen: list[argparse.ArgumentParser] = []

    def stop(self, *a, **k):
        seen.append(self)
        raise SystemExit(0)

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", stop)
    for name in ("qc", "flash-scan", "compare"):
        try:
            cli.main([name, "x"])
        except SystemExit:
            pass
    assert len(seen) == 3
    for parser in list(seen):
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                assert all(choice.help for choice in action._choices_actions)
                seen.extend(action.choices.values())
    for parser in seen:
        for action in parser._actions:
            assert action.help or isinstance(action, argparse._SubParsersAction), f"{parser.prog}: {action.dest}"
        parser.format_help()


def test_pairs_with_other_names_are_mentioned(tmp_path: Path) -> None:
    for name in ("a/home.png", "a/zoo.png", "b/one.png", "b/two.png"):
        _picture(tmp_path / name, (9, 9, 9))
    res = parity.compare_frame_dirs(tmp_path / "a", tmp_path / "b")
    assert res["verdict"] == "PASS" and [w for w in res["warnings"] if "home.png was compared with one.png" in w]
    assert parity.compare_frame_dirs(tmp_path / "a", tmp_path / "a")["warnings"] == []
