"""What `eyecanndy qc` tells about files as they arrive in practice: cut, turned, badly named, half silent."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from eyecanndy import __main__ as cli
from eyecanndy import build, qc

TONE = "aevalsrc=0.21*sin(2*PI*440*t)|0.21*sin(2*PI*440*t):s=48000"
LOUD = "aevalsrc=0.95*sin(2*PI*440*t)|0.95*sin(2*PI*440*t):s=48000"
X264 = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac"]


def _ff(*args: str | bytes | Path) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True, stdin=subprocess.DEVNULL)


def _clip(dst: Path, *, seconds: float = 2, vf: str = "null", sound: str = TONE, sound_s: float | None = None, extra: tuple = ()) -> Path:
    _ff(
        "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=30:d={seconds}",
        "-f", "lavfi", "-i", f"{sound}:d={seconds if sound_s is None else sound_s}",
        "-vf", vf, *X264, *extra, str(dst),
    )  # fmt: skip
    return dst


@pytest.fixture(scope="module")
def clean(tmp_path_factory) -> Path:
    return _clip(tmp_path_factory.mktemp("qc") / "clean.mp4", extra=("-movflags", "+faststart"))


def _cut(src: Path, dst: Path, share: float) -> Path:
    data = src.read_bytes()
    dst.write_bytes(data[: int(len(data) * share)])
    return dst


def test_a_file_that_is_cut_short_fails(tmp_path: Path, clean: Path) -> None:
    half = qc.audit_video(_cut(clean, tmp_path / "half.mp4", 0.5))
    assert (half["status"], half["exit_code"]) == ("FAIL", 1)
    assert half["gates"]["container_valid"] == "FAIL"
    assert "cut short" in half["details"]["container_valid"]
    assert "of 2.0 s" in half["details"]["container_valid"]
    assert "again" in half["details"]["container_valid"]

    mkv = tmp_path / "whole.mkv"
    _ff("-i", clean, "-c", "copy", mkv)
    assert qc.audit_video(_cut(mkv, tmp_path / "half.mkv", 0.6), skip_flash=True)["gates"]["container_valid"] == "FAIL"


def test_a_file_that_lost_only_its_sound_fails(tmp_path: Path) -> None:
    """In a fragmented file the end of the data can be sound alone: the picture is complete then."""
    frag = _clip(tmp_path / "frag.mp4", extra=("-movflags", "frag_keyframe+empty_moov"))
    assert qc.audit_video(frag, skip_flash=True)["gates"]["container_valid"] == "PASS"
    rep = qc.audit_video(_cut(frag, tmp_path / "half_sound.mp4", 0.95), skip_flash=True)
    assert (rep["status"], rep["gates"]["container_valid"], rep["gates"]["no_black_or_freeze"]) == ("FAIL", "FAIL", "PASS")
    assert "sound" in rep["details"]["container_valid"]


def test_a_healthy_cut_without_reencoding_passes(tmp_path: Path, clean: Path) -> None:
    part = tmp_path / "part.mp4"
    _ff("-ss", "0.7", "-i", clean, "-c", "copy", part)
    rep = qc.audit_video(part)
    assert (rep["status"], rep["warnings"]) == ("PASS", []), rep["details"]


GAP = "drawbox=0:0:iw:ih:c=black:t=fill:enable='between(t,1,1.55)'"


def test_black_and_frozen_parts_are_listed_with_their_times(tmp_path: Path) -> None:
    rep = qc.audit_video(_clip(tmp_path / "gap.mp4", seconds=2.2, vf=f"{GAP},tpad=stop_mode=clone:stop_duration=0.8", sound_s=3), skip_flash=True)
    assert rep["gates"]["no_black_or_freeze"] == "FAIL"
    black, freeze = rep["metrics"]["black_or_freeze"]
    assert rep["metrics"]["black_or_freeze_count"] == 2  # the black part does not count again as a frozen one
    assert black == {"kind": "black", "start": pytest.approx(1.0, abs=0.04), "end": pytest.approx(1.567, abs=0.04)}
    assert freeze == {"kind": "freeze", "start": pytest.approx(2.2, abs=0.15), "end": pytest.approx(3.0, abs=0.07)}
    said = rep["details"]["no_black_or_freeze"]
    assert "Black from 1.00 to 1.57 s" in said
    assert "--allow 1-1.57" in said
    assert (rep["thresholds"]["black_min_s"], rep["thresholds"]["freeze_min_s"]) == (0.05, 0.5)


def test_the_limits_for_black_and_frozen_parts_are_exact(tmp_path: Path) -> None:
    """One black frame at 24 or 30 frames per second is shorter than 0.05 s, two are longer. Fourteen equal frames are no freeze yet."""

    def count(rate: int, vf: str) -> int | None:
        clip = tmp_path / f"{rate}.mp4"
        _ff("-f", "lavfi", "-i", f"testsrc2=s=320x180:r={rate}:d=1.5", "-vf", vf, "-c:v", "libx264", "-qp", "0", "-preset", "ultrafast", "-pix_fmt", "yuv420p", clip)
        return build.black_or_freeze(clip)

    black = "drawbox=0:0:iw:ih:c=black:t=fill:enable='between(n,10,{})'"
    for rate in (24, 30):
        assert [count(rate, black.format(last)) for last in (10, 11)] == [0, 1], rate
    held = "loop=loop={}:size=1:start=10"  # frame 10 stays for that many frames more
    assert [count(30, held.format(more)) for more in (13, 16)] == [0, 1]


def test_a_fade_or_hold_that_is_meant_can_be_allowed(tmp_path: Path, capsys) -> None:
    clip = _clip(tmp_path / "meant.mp4", seconds=2.2, vf=f"{GAP},tpad=stop_mode=clone:stop_duration=0.8", sound_s=3)

    def run(*allow: str) -> tuple[int, dict]:
        args = [part for window in allow for part in ("--allow", window)]
        code = qc.main([str(clip), "--skip-flash", *args])
        return code, json.loads(capsys.readouterr().out)

    code, rep = run("1-1.6", "2-3")
    assert (code, rep["status"], rep["gates"]["no_black_or_freeze"]) == (0, "PASS_WITH_SKIPS", "PASS")
    assert [(e["kind"], e["allowed"]) for e in rep["exceptions"]] == [("black", "1-1.6"), ("freeze", "2-3")]
    assert rep["exceptions"][0]["start"] == pytest.approx(1.0, abs=0.04)
    assert rep["metrics"]["black_or_freeze"] == []
    assert rep["thresholds"]["allow"] == ["1-1.6", "2-3"]
    assert rep["warnings"] == []

    code, rep = run("1-1.3", "2-3", "0.2-0.4")
    assert (code, rep["gates"]["no_black_or_freeze"]) == (1, "FAIL")  # only a window that covers the whole part counts
    assert [e["kind"] for e in rep["metrics"]["black_or_freeze"]] == ["black"]
    assert any("0.2-0.4" in w for w in rep["warnings"])

    without = json.loads((qc.main([str(clip), "--skip-flash"]), capsys.readouterr().out)[1])
    assert (without["status"], without["exceptions"], without["thresholds"]["allow"]) == ("FAIL", [], [])


@pytest.mark.parametrize("window", ["5", "3-1", "a-b", "1-", "nan-2", "1-inf"])
def test_a_window_that_makes_no_sense_is_refused(window: str, clean: Path, capsys) -> None:
    assert qc.main([str(clean), "--allow", window]) == 2
    assert "0-1.5" in capsys.readouterr().err  # an example of the right form


def test_windows_can_come_from_python_or_json(tmp_path: Path, clean: Path) -> None:
    clip = _clip(tmp_path / "gap.mp4", vf=GAP)
    rep = qc.audit_video(clip, skip_flash=True, allow=json.loads("[[1, 1.6]]"))
    assert (rep["status"], [e["allowed"] for e in rep["exceptions"]]) == ("PASS_WITH_SKIPS", ["1-1.6"])
    for wrong in ([5], [(1, 2, 3)], [("a", "b")], [(None, 2)], (1, 2), [(2, 1)], [(-1, 1)], [(0, float("nan"))]):
        rep = qc.audit_video(clean, allow=wrong)
        assert (rep["status"], rep["exit_code"]) == ("ERROR", 2), wrong
        assert "0-1.5" in rep["error"], wrong


def test_allow_never_covers_flashing(tmp_path: Path) -> None:
    strobe = tmp_path / "strobe.mp4"
    _ff(
        "-f", "lavfi", "-i", "color=c=0x202020:s=320x180:r=30:d=2", "-f", "lavfi", "-i", f"{TONE}:d=2",
        "-vf", "drawbox=0:0:iw:ih:c=white:t=fill:enable='lt(mod(n,6),3)'", *X264, strobe,
    )  # fmt: skip
    rep = qc.audit_video(strobe, allow=[(0, 2)])
    assert (rep["status"], rep["gates"]["no_flash_hazard"]) == ("FAIL", "FAIL")
    assert "5 flashes in one second" in rep["details"]["no_flash_hazard"]


def test_a_last_picture_that_stays_too_long_is_found_in_an_uneven_clip(tmp_path: Path) -> None:
    """Screen recordings write no new picture while nothing moves. The viewer still sees a frozen picture."""
    even = _clip(tmp_path / "even.mp4", seconds=1, sound_s=3)
    held = tmp_path / "held.mp4"
    _ff("-i", even, "-c", "copy", "-bsf:v", "setts=duration='if(eq(N,29),2/TB,DURATION)'", held)
    rep = qc.audit_video(held, skip_flash=True)
    assert rep["gates"]["no_black_or_freeze"] == "FAIL"
    [event] = rep["metrics"]["black_or_freeze"]
    assert event == {"kind": "freeze", "start": pytest.approx(0.97, abs=0.1), "end": pytest.approx(3.0, abs=0.1)}


def test_sound_that_ends_early_and_extra_tracks_are_mentioned(tmp_path: Path) -> None:
    short = qc.audit_video(_clip(tmp_path / "short.mkv", sound_s=0.8), skip_flash=True)
    assert (short["status"], short["exit_code"]) == ("PASS_WITH_SKIPS", 0)
    assert short["metrics"]["audio_duration_s"] == pytest.approx(0.8, abs=0.1)
    assert ["ends at 0.8 s" in w for w in short["warnings"]] == [True]

    long = qc.audit_video(_clip(tmp_path / "long.mp4", seconds=1, sound_s=2.5), skip_flash=True)
    assert ["after the picture has ended" in w for w in long["warnings"]] == [True]

    two = tmp_path / "two.mp4"
    _ff(
        "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=2", "-f", "lavfi", "-i", "aevalsrc=0.21*sin(2*PI*440*t):s=48000:d=2",
        "-f", "lavfi", "-i", f"{LOUD}:d=2", "-map", "0", "-map", "1", "-map", "2", *X264, two,
    )  # fmt: skip
    rep = qc.audit_video(two, skip_flash=True)
    # FFmpeg alone would take the track with more channels, the loud one. People hear the first.
    assert rep["gates"]["loudness_in_band"] == "PASS", rep["details"]
    assert rep["metrics"]["audio_tracks"] == 2
    assert ["2 sound tracks" in w for w in rep["warnings"]] == [True]


def test_a_turned_phone_clip_is_reported_as_people_see_it(tmp_path: Path, clean: Path) -> None:
    turned = tmp_path / "turned.mp4"
    _ff("-display_rotation", "90", "-i", clean, "-c", "copy", turned)
    rep = qc.audit_video(turned, skip_flash=True)
    assert (rep["video"]["width"], rep["video"]["height"]) == (180, 320)
    assert rep["video"]["rotation"] in (90, 270)
    assert (rep["safe_rect"]["aspect_class"], rep["safe_rect"]["width"]) == ("vertical_9_16", 180)


def test_names_with_a_dash_or_a_colon_are_read(tmp_path: Path, clean: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    for name in ("-dash.mp4", "12:30 tour.mp4"):
        shutil.copy(clean, name)
        assert qc.main(["--skip-flash", "--json", "--", name]) == 0
        assert json.loads(capsys.readouterr().out)["video"]["file"] == name


def test_each_unreadable_input_has_its_own_message(tmp_path: Path) -> None:
    (tmp_path / "empty.mp4").touch()
    (tmp_path / "notes.mp4").write_text("no video at all", encoding="utf-8")
    _ff("-f", "lavfi", "-i", f"{TONE}:d=1", tmp_path / "song.m4a")
    for name, said, container in (
        ("missing.mp4", "file not found", "ERROR"),
        (".", "this is a folder", "ERROR"),
        ("empty.mp4", "the file is empty", "FAIL"),
        ("notes.mp4", "not a readable video", "FAIL"),
        ("song.m4a", "no video picture", "FAIL"),
    ):
        rep = qc.audit_video(tmp_path / name)
        assert (rep["status"], rep["exit_code"]) == ("ERROR", 2)
        assert said in rep["error"]
        assert rep["gates"]["container_valid"] == container, name
    band = qc.audit_video(tmp_path / "missing.mp4", lufs_min=-10, lufs_max=-20)
    assert band["gates"]["container_valid"] == "ERROR"  # nobody has looked at the file


def test_a_missing_ffmpeg_is_named(tmp_path: Path, clean: Path, monkeypatch, capsys) -> None:
    (tmp_path / "ffprobe").symlink_to(shutil.which("ffprobe"))
    monkeypatch.setenv("PATH", str(tmp_path))
    assert qc.main([str(clean)]) == 2
    rep = json.loads(capsys.readouterr().out)
    assert rep["error"].startswith("ffmpeg not found on PATH")
    assert (rep["status"], rep["gates"]["container_valid"]) == ("ERROR", "ERROR")


def test_a_report_that_cannot_be_written_is_said_before_the_work(tmp_path: Path, clean: Path, monkeypatch, capsys) -> None:
    (tmp_path / "file").write_text("x", encoding="utf-8")
    monkeypatch.setattr(qc, "audit_video", lambda *a, **k: pytest.fail("the video was checked for nothing"))
    for target, said in ((tmp_path, "is a folder"), (tmp_path / "file" / "qc.json", "cannot write")):
        assert qc.main([str(clean), "--out", str(target)]) == 2
        rep = json.loads(capsys.readouterr().out)
        assert (rep["status"], rep["gates"]["container_valid"]) == ("ERROR", "ERROR")
        assert said in rep["error"]
        assert "--out" in rep["error"]


def test_the_report_never_replaces_another_kind_of_file(tmp_path: Path, clean: Path, capsys) -> None:
    other = tmp_path / "other.mp4"
    shutil.copy(clean, other)
    assert qc.main([str(clean), "--skip-flash", "--out", str(other)]) == 2
    assert "is not a report" in json.loads(capsys.readouterr().out)["error"]
    assert other.read_bytes() == clean.read_bytes()

    report = tmp_path / "qc.json"
    for _ in range(2):  # an earlier report is replaced
        assert qc.main([str(clean), "--skip-flash", "--out", str(report)]) == 0


def test_the_result_is_printed_even_when_the_disk_is_full(tmp_path: Path, clean: Path, monkeypatch, capsys) -> None:
    def full(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "write_text", full)
    assert qc.main([str(clean), "--skip-flash", "--out", str(tmp_path / "qc.json")]) == 2
    out, err = capsys.readouterr()
    assert json.loads(out)["status"] == "PASS_WITH_SKIPS"
    assert "No space left on device" in err


def test_old_camera_metadata_does_not_stop_the_check(tmp_path: Path, clean: Path) -> None:
    latin = tmp_path / "latin.mkv"
    _ff("-i", clean, "-c", "copy", "-metadata", b"title=caf\xe9 black_start:0 black_end:9 partial file", latin)
    rep = qc.audit_video(latin, skip_flash=True)
    assert rep["status"] == "PASS_WITH_SKIPS", rep["details"]


def test_a_loop_over_a_list_keeps_its_list(tmp_path: Path, clean: Path) -> None:
    names = ["a.mp4", "b.mp4", "c.mp4"]
    for name in names:
        os.link(clean, tmp_path / name)
    loop = f'while read -r f; do "{sys.executable}" -m eyecanndy qc "$f" --skip-flash --json; done'
    env = os.environ | {"PYTHONPATH": str(Path(qc.__file__).parents[1])}
    r = subprocess.run(["bash", "-c", loop], input="\n".join(names) + "\n", capture_output=True, encoding="utf-8", cwd=tmp_path, env=env, check=True)
    assert [json.loads(ln)["video"]["file"] for ln in r.stdout.splitlines()] == names


def test_one_channel_is_as_loud_as_the_same_sound_on_two(tmp_path: Path) -> None:
    """A phone plays a mono file on every speaker, so it must not look 3 LU quieter than it is."""
    loud = []
    for name, sound in (("one", TONE.replace("|0.21*sin(2*PI*440*t)", "")), ("two", TONE)):
        clip = _clip(tmp_path / f"{name}.mov", sound=sound, extra=("-c:a", "pcm_s16le"))
        metrics = qc.audit_video(clip, skip_flash=True)["metrics"]
        loud.append((metrics["integrated_lufs"], metrics["true_peak_dbtp"]))
    assert loud[0] == pytest.approx(loud[1], abs=0.1), loud


def test_loudness_says_how_far_off_it_is(tmp_path: Path) -> None:
    def detail(sound: str, **limits: float) -> str:
        rep = qc.audit_video(_clip(tmp_path / "level.mp4", seconds=1, sound=sound), skip_flash=True, **limits)
        assert rep["gates"]["loudness_in_band"] == "FAIL"
        return rep["details"]["loudness_in_band"]

    loud = detail(LOUD)
    assert "louder than the limit of -12" in loud and "Lower the sound by about 13 dB" in loud
    quiet = detail("aevalsrc=0.05*sin(2*PI*440*t)|0.05*sin(2*PI*440*t):s=48000")
    assert "quieter than the limit of -16" in quiet and "Raise the sound by about" in quiet
    assert "peak" in detail(TONE, max_peak=-20)
    assert "silent" in detail("aevalsrc=0:s=48000")


def test_a_person_at_a_terminal_gets_one_line_per_check(tmp_path: Path, clean: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    assert qc.main([str(clean), "--skip-flash"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "clean.mp4" in lines[0] and "320x180" in lines[0]
    assert [ln.split()[0] for ln in lines[1:6]] == ["PASS", "PASS", "PASS", "PASS", "SKIPPED"]
    assert any(ln.startswith("Not checked") and "stripes" in ln for ln in lines)
    assert "exit code 0" in lines[-1]

    assert qc.main([str(tmp_path / "missing.mp4")]) == 2
    out, err = capsys.readouterr()
    assert out == ""
    assert err.startswith("eyecanndy qc: file not found")

    assert qc.main([str(clean), "--skip-flash", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["not_checked"]  # --json wins over the terminal


def test_a_long_clip_says_how_long_the_check_takes(tmp_path: Path, clean: Path, capsys) -> None:
    long = tmp_path / "long.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=s=96x54:r=5:d=21", "-f", "lavfi", "-i", f"{TONE}:d=21", *X264, long)
    assert qc.main([str(long), "--json"]) == 0
    out, err = capsys.readouterr()
    assert json.loads(out)["status"] == "PASS"
    assert len(err.splitlines()) == 1 and "21 s long" in err and "takes about" in err
    assert qc.main([str(clean), "--json"]) == 0
    assert capsys.readouterr().err == ""


def test_ctrl_c_stops_a_long_check_at_once(tmp_path: Path, clean: Path) -> None:
    long = tmp_path / "long.mp4"
    _ff("-stream_loop", "59", "-i", clean, "-c", "copy", long)
    env = os.environ | {"PYTHONPATH": str(Path(qc.__file__).parents[1])}
    with subprocess.Popen(
        [sys.executable, "-m", "eyecanndy", "qc", str(long)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, start_new_session=True
    ) as p:
        assert "long, the check takes about" in p.stderr.readline()
        time.sleep(1)
        os.killpg(p.pid, signal.SIGINT)  # a terminal sends it to every program of the command
        pressed = time.monotonic()
        out, err = p.communicate(timeout=120)
    assert (p.returncode, out, err) == (130, "", "eyecanndy qc: stopped\n")
    assert time.monotonic() - pressed < 5


def test_planned_black_is_no_event(tmp_path: Path) -> None:
    """`eyecanndy build` knows from the plan which black is meant, also when it is the last thing in the video."""
    clip = _clip(tmp_path / "end.mp4", seconds=1, vf="tpad=stop_mode=add:stop_duration=0.9:color=black", sound_s=1.9)
    assert build.scan_black_freeze(clip)[0] == 1
    count, excused = build.scan_black_freeze(clip, [{"t": 1.0, "dur": 0.9}])
    assert (count, len(excused)) == (0, 1)
    assert build.scan_black_freeze(tmp_path / "missing.mp4") == (None, [])


def test_qc_runs_from_the_command_line(clean: Path, capsys) -> None:
    assert cli.main(["qc", str(clean), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["all_gates_run"] is True
