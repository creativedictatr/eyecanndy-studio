"""The flashing check: numbers that must not move, every picture shape, uneven frame rates, damaged files, the command line."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction as F
from pathlib import Path

import pytest

from eyecanndy import __main__ as cli
from eyecanndy import flash_screen

GATES = ("general_screen", "general_field", "red_screen", "red_field")
FAST, SLOW = "lt(mod(N,6),3)", "lt(mod(N,12),6)"

# Exact pictures: frame rate, then the red, green and blue value of every pixel.
CLIPS = {
    "steady": (30, "128", "128", "128"),
    "2 Hz": (24, f"255*{SLOW}", f"255*{SLOW}", f"255*{SLOW}"),
    "4 Hz": (24, f"255*{FAST}", f"255*{FAST}", f"255*{FAST}"),
    "5 Hz": (30, f"255*{FAST}", f"255*{FAST}", f"255*{FAST}"),
    "5 Hz red": (30, f"255*{FAST}", "0", "0"),
    "5 Hz red and grey of one brightness": (30, f"if({FAST},255,127)", f"if({FAST},0,127)", f"if({FAST},0,127)"),
    "small area": (30, *[f"255*{FAST}*lt(X,7)*lt(Y,7)"] * 3),
    "larger area": (30, *[f"255*{FAST}*lt(X,9)*lt(Y,9)"] * 3),
    "moving checks": (30, *["255*mod(floor((X+2*N)/8)+floor(Y/8),2)"] * 3),
    "moving colours": (30, "mod(X*7+N*31,256)", "mod(Y*11+N*17,256)", "mod((X+Y)*5+N*23,256)"),
}
# What the scanner of version 2.2.0 said about them: transitions in the worst second, largest area, time of the first
# transition in that second, and how many transitions the stricter readings add.
GOLDEN = {
    "steady": ((0, 0, 0, 0), (0.0, 0.0, 0.0, 0.0), {}, {}),
    "2 Hz": (
        (4, 4, 0, 0),
        (1.0, 1.0, 0.0, 0.0),
        {"general_screen": 0.25, "general_field": 0.25},
        {"general_screen": {"summed_ramp": 0, "separate_areas": 0}, "general_field": {"summed_ramp": 0}},
    ),
    "4 Hz": (
        (8, 8, 0, 0),
        (1.0, 1.0, 0.0, 0.0),
        {"general_screen": 0.12, "general_field": 0.12},
        {"general_screen": {"summed_ramp": 0, "separate_areas": 0}, "general_field": {"summed_ramp": 0}},
    ),
    "5 Hz": (
        (10, 10, 0, 0),
        (1.0, 1.0, 0.0, 0.0),
        {"general_screen": 0.1, "general_field": 0.1},
        {"general_screen": {"summed_ramp": 0, "separate_areas": 0}, "general_field": {"summed_ramp": 0}},
    ),
    "5 Hz red": (
        (10, 10, 10, 10),
        (1.0, 1.0, 1.0, 1.0),
        {"general_screen": 0.1, "general_field": 0.1, "red_screen": 0.1, "red_field": 0.1},
        {
            "general_screen": {"summed_ramp": 0, "separate_areas": 0},
            "general_field": {"summed_ramp": 0},
            "red_screen": {"wcag20_red_only": 10, "separate_areas": 0},
            "red_field": {"wcag20_red_only": 10},
        },
    ),
    "5 Hz red and grey of one brightness": (
        (0, 0, 10, 10),
        (0.0, 0.0, 1.0, 1.0),
        {"red_screen": 0.1, "red_field": 0.1},
        {"red_screen": {"wcag20_red_only": 0, "separate_areas": 0}, "red_field": {"wcag20_red_only": 0}},
    ),
    "small area": ((0, 0, 0, 0), (0.009, 0.225, 0.0, 0.0), {}, {}),
    "larger area": ((0, 10, 0, 0), (0.016, 0.371, 0.0, 0.0), {"general_field": 0.1}, {"general_field": {"summed_ramp": 0}}),
    "moving checks": ((0, 8, 0, 0), (0.25, 0.296, 0.0, 0.0), {"general_field": 0.03}, {"general_field": {"summed_ramp": 0}}),
    "moving colours": (
        (10, 13, 0, 4),
        (0.551, 1.0, 0.111, 0.69),
        {"general_screen": 0.03, "general_field": 0.07, "red_field": 0.2},
        {
            "general_screen": {"summed_ramp": 2, "separate_areas": 2},
            "general_field": {"summed_ramp": 2},
            "red_field": {"wcag20_red_only": 0},
        },
    ),
}


def _ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True, stdin=subprocess.DEVNULL)


def _strobe(dst: Path, *, size: str = "320x180", hz: float = 5, seconds: float = 1.2, box: str = "0:0:iw:ih", vf: str = "null", extra: tuple = ()) -> Path:
    """White on dark grey, `hz` flashes a second inside `box`, 30 fps."""
    period = 1 / hz
    blink = f"drawbox={box}:c=white:t=fill:enable='lt(mod(t+0.001,{period}),{period / 2})'"
    _ff("-f", "lavfi", "-i", f"color=c=0x202020:s={size}:r=30:d={seconds}", "-vf", f"{blink},{vf}", "-c:v", "libx264", "-preset", "ultrafast", *extra, "-pix_fmt", "yuv420p", str(dst))
    return dst


@pytest.fixture(scope="module")
def exact_results(tmp_path_factory) -> dict[str, dict]:
    base = tmp_path_factory.mktemp("exact")

    def scan(item: tuple[str, tuple]) -> tuple[str, dict]:
        name, (fps, r, g, b) = item
        clip = base / f"{name.replace(' ', '_')}.nut"
        _ff("-f", "lavfi", "-i", f"color=black:s=96x54:r={fps}:d=1.2,format=gbrp,geq=r='{r}':g='{g}':b='{b}',format=rgb24", "-c:v", "rawvideo", str(clip))
        return name, flash_screen.scan_video(str(clip))

    with ThreadPoolExecutor(3) as pool:
        return dict(pool.map(scan, CLIPS.items()))


@pytest.mark.parametrize("name", CLIPS)
def test_verdicts_and_numbers_stay_as_they_were(exact_results: dict[str, dict], name: str) -> None:
    res = exact_results[name]
    transitions, area, first, strict = GOLDEN[name]
    assert res["max_transitions_in_1s"] == dict(zip(GATES, transitions, strict=True))
    assert res["max_flashes_in_1s"] == {g: n / 2 for g, n in zip(GATES, transitions, strict=True)}
    assert res["max_concurrent_area"] == dict(zip(GATES, area, strict=True))
    assert res["worst_window_first_transition_s"] == first
    assert res["strict_only"] == strict
    failed = [g for g, n in zip(GATES, transitions, strict=True) if n > 6]
    assert res["failed"] == failed
    assert res["verdict"] == ("FAIL" if failed else "PASS")
    assert res["itu_fail"] is any(g.endswith("_screen") for g in failed)
    assert res["wcag_fail"] is any(g.endswith("_field") for g in failed)
    assert res["fps"] == CLIPS[name][0]


def test_the_same_block_gets_the_same_verdict_in_every_picture_shape(tmp_path: Path) -> None:
    # A quarter of the delivery sizes, so a block of 340x100 pixels is 86x26 here.
    sizes = {"16:9": "480x270", "9:16": "270x480", "1:1": "270x270", "4:5": "270x336"}
    # A phone stores the upright picture lying down and adds "turn it when you play it".
    upright = _strobe(tmp_path / "lying.mp4", size="480x270", box="100:80:26:86")
    turned = tmp_path / "turned.mp4"
    _ff("-display_rotation", "-90", "-i", str(upright), "-c", "copy", str(turned))

    def scan(job: tuple[str, str]) -> dict:
        shape, box = job
        name = f"{shape}_{box}".replace(":", "_")
        return flash_screen.scan_video(str(_strobe(tmp_path / f"{name}.mp4", size=sizes[shape], box=box)))

    wide, tall, small = "80:100:86:26", "80:100:30:64", "80:100:50:22"
    jobs = [(shape, box) for box in (wide, tall, small) for shape in sizes]
    with ThreadPoolExecutor(3) as pool:
        found = dict(zip(jobs, pool.map(scan, jobs), strict=True))
        phone = pool.submit(flash_screen.scan_video, str(turned)).result()

    for box, verdict in ((wide, "FAIL"), (tall, "FAIL"), (small, "PASS")):
        reference = found["16:9", box]
        assert reference["verdict"] == verdict
        for shape in sizes:
            res = found[shape, box]
            assert res["verdict"] == verdict, (shape, box)
            assert res["max_concurrent_area"]["general_field"] == pytest.approx(reference["max_concurrent_area"]["general_field"], abs=0.02), (shape, box)
    assert phone["verdict"] == "FAIL"
    assert phone["max_concurrent_area"]["general_field"] == pytest.approx(found["9:16", wide]["max_concurrent_area"]["general_field"], abs=0.02)


def test_a_weak_strobe_just_above_the_limit_is_found(tmp_path: Path) -> None:
    """Grey 152 and 169 differ by a luminance of 0.102. Quick colour conversion rounded that to less than the limit of 0.1."""
    clip = tmp_path / "weak.mp4"
    _ff("-f", "lavfi", "-i", f"color=s=320x180:r=30:d=2,format=yuv420p,geq=lum='if({FAST},152,169)':cb=128:cr=128", "-c:v", "libx264", "-crf", "10", str(clip))
    got = flash_screen.scan_video(str(clip))
    assert got["verdict"] == "FAIL" and got["max_flashes_in_1s"]["general_screen"] == 5


@pytest.mark.parametrize("rate", ["25", "30000/1001", "30"])
def test_lights_that_dim_together_are_found_at_every_frame_rate(tmp_path: Path, rate: str) -> None:
    """Tiles of four brightnesses dim to a fifth and back in eight frames. The darker ones pass the limit a frame or more later."""
    clip = tmp_path / "wall.mp4"
    tile = "mod(floor(X/8)*3+floor(Y/8)*5,8)"  # half of the tiles never change
    light = f"if(lt({tile},1),0.9,if(lt({tile},2),0.45,if(lt({tile},3),0.22,if(lt({tile},4),0.15,0.3))))"
    pulse = f"if(lt({tile},4),1-0.2*min(mod(N,8),8-mod(N,8)),1)"
    picture = f"geq=lum='16+219*pow({light}*{pulse},1/2.2)',format=yuv420p"
    _ff("-f", "lavfi", "-i", f"color=black:s=384x216:r={rate}:d=2,format=gray,{picture}", "-c:v", "libx264", "-crf", "8", str(clip))
    got = flash_screen.scan_video(str(clip))
    assert got["verdict"] == "FAIL" and got["itu_fail"], got["max_concurrent_area"]


@pytest.mark.parametrize(("rate", "frames", "every"), [("24", 6, 3), ("25", 7, 3), ("30", 8, 3), ("50", 14, 2), ("60", 16, 2)])
def test_a_slow_fade_of_bright_and_dark_lights_is_found(tmp_path: Path, rate: str, frames: int, every: int) -> None:
    """A half or a third of the panels go to black and back together. When the darkest have changed enough, the brightest did so long ago."""
    levels = {6: (0.9, 0.25, 0.14), 7: (0.9, 0.3, 0.15), 8: (0.9, 0.45, 0.22, 0.15), 14: (0.85, 0.36, 0.24, 0.18, 0.145, 0.121, 0.106), 16: (0.85, 0.42, 0.28, 0.21, 0.168, 0.14, 0.12, 0.106)}[frames]
    x, y = "floor(X/8)", "floor(Y/8)"
    level = "+".join(f"{v}*eq(mod(floor(({x}+{y})/{every})+{y},{len(levels)}),{n})" for n, v in enumerate(levels))
    depth = 0.8 if frames == 8 else 1
    pulse = f"(1-{depth}*min(mod(N,{frames}),{frames}-mod(N,{frames}))/{frames / 2})"
    code = f"255*pow(if(eq(mod({x}+{y},{every}),0),({level})*{pulse},0.9),1/2.2)"
    clip = tmp_path / "panels.nut"
    _ff("-f", "lavfi", "-i", f"color=black:s=384x216:r={rate}:d=2,format=gray,geq=lum='{code}',format=rgb24", "-c:v", "rawvideo", str(clip))
    got = flash_screen.scan_video(str(clip))
    assert got["verdict"] == "FAIL" and got["itu_fail"], got["max_flashes_in_1s"]


@pytest.mark.parametrize(("pan", "times", "verdict"), [("N*1.25", 8, "FAIL"), ("N*3", 8, "FAIL"), ("N*1.25", 12, "PASS"), ("N*3", 10, "PASS")])
def test_lights_that_dim_together_are_found_when_the_camera_moves(tmp_path: Path, pan: str, times: int, verdict: str) -> None:
    """A third of the panels dim together, 3.75 times a second or 3 times and less, and other panels pass over every spot of the screen."""
    x, y = f"floor((X+{pan})/24)", "floor(Y/24)"
    level = "+".join(f"{v}*eq(mod(floor(({x}+{y})/3)+{y},4),{n})" for n, v in enumerate((0.9, 0.45, 0.22, 0.15)))
    pulse = f"(1-0.8*min(mod(N,{times}),{times}-mod(N,{times}))/{times / 2})"
    clip = tmp_path / "pan.nut"
    code = f"255*pow(if(eq(mod({x}+{y},3),0),({level})*{pulse},0.3),1/2.2)"
    _ff("-f", "lavfi", "-i", f"color=black:s=384x216:r=30:d=2.5,format=gray,geq=lum='{code}',format=rgb24", "-c:v", "rawvideo", str(clip))
    got = flash_screen.scan_video(str(clip))
    assert got["verdict"] == verdict, got["max_flashes_in_1s"]


@pytest.mark.parametrize(("times", "verdict"), [(8, "FAIL"), (10, "PASS")])
def test_lights_that_go_up_do_not_hide_the_ones_that_go_down(tmp_path: Path, times: int, verdict: str) -> None:
    """A third of the panels dim while the others brighten a little, so the average stays where it is, and the camera moves."""
    x, y = "floor((X+N)/8)", "floor(Y/8)"
    level = "+".join(f"{v}*eq(mod(floor(({x}+{y})/3)+{y},4),{n})" for n, v in enumerate((0.3, 0.25, 0.2, 0.16)))
    dim = f"(0.8*min(mod(N,{times}),{times}-mod(N,{times}))/{times / 2})"
    clip = tmp_path / "balanced.nut"
    code = f"255*pow(if(eq(mod({x}+{y},3),0),({level})*(1-{dim}),0.315+0.09*{dim}/0.8),1/2.2)"
    _ff("-f", "lavfi", "-i", f"color=black:s=384x216:r=30:d=2.5,format=gray,geq=lum='{code}',format=rgb24", "-c:v", "rawvideo", str(clip))
    got = flash_screen.scan_video(str(clip))
    assert got["verdict"] == verdict, got["max_flashes_in_1s"]


@pytest.mark.parametrize(("rate", "times", "verdict"), [("25", 8, "FAIL"), ("50", 16, "FAIL"), ("30", 10, "PASS"), ("24", 8, "PASS")])
def test_just_over_three_flashes_a_second_are_found_in_panels_of_any_brightness(tmp_path: Path, rate: str, times: int, verdict: str) -> None:
    """3.125 flashes a second. The bright panels have changed by 10 % several frames before the dark ones."""
    x, y = "floor(X/8)", "floor(Y/8)"
    level = "+".join(f"{v}*eq(mod(floor(({x}+{y})/3)+{y},4),{n})" for n, v in enumerate((0.9, 0.45, 0.22, 0.15)))
    pulse = f"(1-0.8*min(mod(N,{times}),{times}-mod(N,{times}))/{times / 2})"
    clip = tmp_path / "over.nut"
    code = f"255*pow(if(eq(mod({x}+{y},3),0),({level})*{pulse},0.315),1/2.2)"
    _ff("-f", "lavfi", "-i", f"color=black:s=384x216:r={rate}:d=3,format=gray,geq=lum='{code}',format=rgb24", "-c:v", "rawvideo", str(clip))
    got = flash_screen.scan_video(str(clip))
    assert got["verdict"] == verdict, got["max_flashes_in_1s"]


def test_a_slow_fade_three_times_a_second_or_less_passes(tmp_path: Path) -> None:
    clip = tmp_path / "calm.nut"
    code = "255*pow(if(eq(mod(floor(X/8)+floor(Y/8),2),0),0.5*(1-min(mod(N,24),24-mod(N,24))/12),0.9),1/2.2)"
    _ff("-f", "lavfi", "-i", f"color=black:s=384x216:r=60:d=2,format=gray,geq=lum='{code}',format=rgb24", "-c:v", "rawvideo", str(clip))
    assert flash_screen.scan_video(str(clip))["verdict"] == "PASS"


def test_text_that_rolls_by_does_not_flash_together(tmp_path: Path) -> None:
    """Every spot changes as often as in a strobe, but never the same spots together."""
    clip = tmp_path / "roll.nut"
    line = "gt(sin(X/3+floor((Y+N*2)/14)*7)*sin(X/11+floor((Y+N*2)/14)),0.1)*lt(mod(Y+N*2,14),6)"
    _ff("-f", "lavfi", "-i", f"color=black:s=384x216:r=30:d=3,format=gray,geq=lum='16+200*{line}',format=rgb24", "-c:v", "rawvideo", str(clip))
    got = flash_screen.scan_video(str(clip))
    assert got["max_flashes_in_1s"]["general_screen"] <= 3, got["max_flashes_in_1s"]


def test_uneven_frame_rates_do_not_hide_a_strobe(tmp_path: Path) -> None:
    def copy(clip: Path, name: str) -> Path:
        _ff("-i", str(clip), "-c", "copy", str(tmp_path / name))
        return tmp_path / name

    def starts_slowly(name: str, period: int) -> Path:
        """Still at 15 fps for 8 s, then 60 fps with one white frame in every `period`."""
        dst = tmp_path / name
        blink = f"drawbox=0:0:iw:ih:c=white:t=fill:enable='gt(t,8)*not(mod(n,{period}))'"
        slow = "select='if(lt(t,8),not(mod(n,4)),1)'"
        _ff("-f", "lavfi", "-i", "color=c=0x202020:s=320x180:r=60:d=9", "-vf", f"{blink},{slow}", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(dst))
        return dst

    # Mostly still, with a strobe at the start: few frames on average, 30 a second where it matters.
    sparse = _strobe(tmp_path / "sparse.mkv", seconds=6, vf="select='lt(t,1.5)+not(mod(n,30))'")
    # Every frame is there, but every other one is 8 ms late, as in phone and screen recordings.
    jitter = _strobe(tmp_path / "jitter.mkv", seconds=2, vf="settb=1/1000,setpts='PTS+mod(N,2)*8'", extra=("-enc_time_base", "1/1000"))
    clips = {
        copy(sparse, "sparse.mp4"): 5,
        copy(jitter, "jitter.mp4"): 5,
        copy(starts_slowly("late.mkv", 2), "late.mp4"): 30,  # FFmpeg calls this one 15 fps
        # An MKV copy states the average, 20 fps, as if the clip kept it: then every white frame is left out.
        copy(copy(starts_slowly("late3.mkv", 3), "late3.mp4"), "stated.mkv"): 20,
    }
    for clip, flashes in clips.items():
        res = flash_screen.scan_video(str(clip))
        assert res["verdict"] == "FAIL", (clip.name, res["fps"], res["max_flashes_in_1s"])
        assert res["max_flashes_in_1s"]["general_screen"] == pytest.approx(flashes, abs=1), clip.name


def test_a_clock_in_place_of_a_frame_rate_does_not_blow_up_the_scan() -> None:
    rate = flash_screen.scan_rate
    assert rate(F(30000, 1001), F(30000, 1001)) == F(30000, 1001)
    assert rate(F(240), F(240)) == 240  # a real slow-motion clip
    assert rate(F(90000), F(2980, 100)) == 120
    assert rate(F(1000), F(1000)) == 120  # browser recordings
    assert rate(F(30), F(77, 10)) == 60
    assert rate(F(15), F(30)) == 60
    assert rate(F(30), F(2993, 100)) == 60  # a phone that keeps its rate only roughly
    assert rate(None, None) == 60


def test_a_file_that_is_cut_short_is_not_called_safe(tmp_path: Path) -> None:
    for name in ("cut.mp4", "cut.mkv"):
        whole = tmp_path / f"whole_{name}"
        _ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(whole))
        assert flash_screen.scan_video(str(whole))["verdict"] == "PASS"
        cut = tmp_path / name
        cut.write_bytes(whole.read_bytes()[: whole.stat().st_size // 2])
        res = flash_screen.scan_video(str(cut))
        assert res["verdict"] == "ERROR", name
        assert "cut short" in res["error"]

    # Only what FFmpeg reports counts, not a name that sounds like it.
    named = tmp_path / "File ended prematurely, partial file.mp4"
    os.link(tmp_path / "whole_cut.mp4", named)
    assert flash_screen.scan_video(str(named))["verdict"] == "PASS"

    # A strobe in the part that can be read stays a failure.
    whole = _strobe(tmp_path / "strobe.mp4", seconds=4, extra=("-movflags", "+faststart"))
    cut = tmp_path / "strobe_cut.mp4"
    cut.write_bytes(whole.read_bytes()[: whole.stat().st_size * 3 // 4])
    assert flash_screen.scan_video(str(cut))["verdict"] == "FAIL"


def test_the_result_says_what_was_not_checked(exact_results: dict[str, dict]) -> None:
    res = exact_results["steady"]
    said = " ".join(res["not_checked"])
    assert "patterns" in said and "stripes" in said and "five seconds" in said
    assert "not a certificate" in res["note"] and "SDR" in res["note"]


def test_flash_scan_takes_the_video_with_or_without_the_option(tmp_path: Path, capsys, monkeypatch) -> None:
    clip = _strobe(tmp_path / "x.mp4", hz=1, seconds=0.5)
    monkeypatch.chdir(tmp_path)
    for name in ("-dash.mp4", "12:30 tour.mp4", "çiçek ışığı.mp4"):
        os.link(clip, name)
    for args in (["x.mp4"], ["--video", "x.mp4"], ["--video", "12:30 tour.mp4"], ["--", "-dash.mp4"], ["./-dash.mp4"], ["çiçek ışığı.mp4"]):
        assert cli.main(["flash-scan", *args]) == 0, args
        assert json.loads(capsys.readouterr().out.splitlines()[-1])["verdict"] == "PASS"


def test_flash_scan_names_the_problem(tmp_path: Path, capsys, monkeypatch) -> None:
    text = tmp_path / "list.txt"
    text.write_text("a.mp4\nb.mp4\n", encoding="utf-8")
    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")
    sound = tmp_path / "only.wav"
    _ff("-f", "lavfi", "-i", "sine=d=0.2", str(sound))
    for path, words in (
        (tmp_path / "nowhere.mp4", "file not found"),
        (tmp_path, "this is a folder"),
        (empty, "the file is empty"),
        (text, "not a readable video"),
        (sound, "no video picture"),
    ):
        assert flash_screen.main([str(path)]) == 2
        res = json.loads(capsys.readouterr().out)
        assert res["verdict"] == "ERROR"
        assert words in res["error"], res["error"]

    for args in ([], ["a.mp4", "--video", "b.mp4"]):
        with pytest.raises(SystemExit) as stop:
            flash_screen.main(args)
        assert stop.value.code == 2
        assert "give one VIDEO" in capsys.readouterr().err

    monkeypatch.setenv("PATH", "/nonexistent")
    assert flash_screen.main([str(sound)]) == 2
    assert "ffprobe" in json.loads(capsys.readouterr().out)["error"]


def test_flash_scan_help_is_usable(capsys) -> None:
    with pytest.raises(SystemExit) as stop:
        flash_screen.main(["--help"])
    assert stop.value.code == 0
    said = capsys.readouterr().out
    assert "eyecanndy flash-scan" in said
    for word in ("--video", "--table", "Exit code", "certificate"):
        assert word in said


def test_brightness_table_needs_its_own_option_and_some_numbers(tmp_path: Path, capsys) -> None:
    table = tmp_path / "yavg.txt"
    table.write_text("".join(f"{k / 30:.4f} {235 if k % 6 < 3 else 16}\n" for k in range(45)), encoding="utf-8")
    assert flash_screen.main(["--table", str(table)]) == 1
    assert "max_flashes_in_1s 5" in capsys.readouterr().out
    table.write_text("frame one\nframe two bright\n", encoding="utf-8")
    assert flash_screen.main(["--table", str(table)]) == 2
    assert "no brightness values" in capsys.readouterr().err
    assert flash_screen.main(["--table", str(tmp_path / "nowhere.txt")]) == 2
    assert "nowhere.txt" in capsys.readouterr().err


def test_the_scanner_runs_as_a_single_file(tmp_path: Path) -> None:
    clip = _strobe(tmp_path / "strobe.mp4")
    alone = tmp_path / "elsewhere" / "scan.py"
    alone.parent.mkdir()
    alone.write_bytes(Path(flash_screen.__file__).read_bytes())
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    r = subprocess.run([sys.executable, "-I", str(alone), "--video", str(clip)], capture_output=True, text=True, env=env, check=False)
    assert r.returncode == 1, r.stderr
    assert json.loads(r.stdout.splitlines()[-1])["verdict"] == "FAIL"
    assert r.stderr == ""  # no progress line when nobody is watching


def test_metadata_that_is_not_utf8_does_not_stop_the_scan(tmp_path: Path) -> None:
    clip = _strobe(tmp_path / "plain.mp4", hz=1, seconds=0.5, extra=("-metadata", "title=cafXX"))
    odd = tmp_path / "odd.mp4"
    odd.write_bytes(clip.read_bytes().replace(b"cafXX", b"caf\xe9\xe9"))
    assert flash_screen.scan_video(str(odd))["verdict"] == "PASS"


def test_progress_is_reported_while_scanning(tmp_path: Path) -> None:
    clip = _strobe(tmp_path / "clip.mp4", hz=1, seconds=2)
    seen: list[float] = []
    flash_screen.scan_video(str(clip), progress=seen.append)
    assert seen == sorted(seen)
    assert seen and 0 < seen[0] < 0.5 and seen[-1] <= 1


def test_a_person_at_a_terminal_sees_a_percentage(tmp_path: Path, capsys, monkeypatch) -> None:
    clip = _strobe(tmp_path / "clip.mp4", hz=1, seconds=1)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    assert flash_screen.main([str(clip)]) == 0
    out, err = capsys.readouterr()
    assert json.loads(out)["verdict"] == "PASS"
    assert "Flash check: 50 %" in err
    assert err.endswith("\r")  # the line is gone when the result appears
