"""The shared media layer: what a clip is, how programs are started, and how errors reach the user."""

from __future__ import annotations

import os
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from eyecanndy import __main__ as cli
from eyecanndy import __version__, atlas_bridge, autoplan, media, preflight
from eyecanndy.errors import UserError


def _ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True, stdin=subprocess.DEVNULL)


def _clip(path: Path, *extra: str, src: str = "testsrc2=s=320x180:r=30:d=0.5") -> Path:
    _ff("-f", "lavfi", "-i", src, *extra, "-pix_fmt", "yuv420p", str(path))
    return path


def test_probe_reads_size_rate_and_sound(tmp_path: Path) -> None:
    clip = tmp_path / "a.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30000/1001:d=1", "-f", "lavfi", "-i", "sine=d=1", "-pix_fmt", "yuv420p", str(clip))
    info = media.probe(clip)
    assert (info.width, info.height, info.rotation) == (320, 180, 0)
    assert info.rate == Fraction(30000, 1001)
    assert info.rate_arg == "30000/1001"
    assert info.has_audio and info.audio[0].channels == 1
    assert info.frames == 30
    assert info.hdr is None


def test_probe_gives_the_shown_size_of_a_rotated_phone_clip(tmp_path: Path) -> None:
    flat = _clip(tmp_path / "flat.mp4")
    turned = tmp_path / "turned.mp4"
    _ff("-display_rotation", "-90", "-i", str(flat), "-c", "copy", str(turned))
    info = media.probe(turned)
    assert (info.coded_width, info.coded_height) == (320, 180)
    assert (info.width, info.height, info.rotation) == (180, 320, 90)


def test_probe_applies_non_square_pixels(tmp_path: Path) -> None:
    clip = _clip(tmp_path / "wide.mp4", "-vf", "setsar=2")
    assert (media.probe(clip).width, media.probe(clip).height) == (640, 180)


@pytest.mark.parametrize(
    ("real", "avg", "expected"),
    [
        (Fraction(30), Fraction(17), Fraction(30)),  # a phone clip with long exposures
        (Fraction(1000), Fraction(2980, 100), Fraction(30000, 1001)),  # a browser recording reports its clock
        (Fraction(90000), None, Fraction(60)),
        (Fraction(120), Fraction(120), Fraction(120)),
    ],
)
def test_pick_rate(real: Fraction, avg: Fraction | None, expected: Fraction) -> None:
    assert media.pick_rate(real, avg) == expected


def test_probe_names_the_problem(tmp_path: Path) -> None:
    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")
    text = tmp_path / "notes.mp4"
    text.write_text("this is not a video", encoding="utf-8")
    sound = tmp_path / "only.wav"
    _ff("-f", "lavfi", "-i", "sine=d=0.2", str(sound))
    for path, words in (
        (tmp_path / "nowhere.mp4", "file not found"),
        (tmp_path, "this is a folder"),
        (empty, "the file is empty"),
        (text, "not a readable video"),
        (sound, "no video picture"),
        ("https://example.com/a.mp4", "only local files"),
    ):
        with pytest.raises(UserError, match=words):
            media.probe(path)


def test_probe_reads_odd_file_names(tmp_path: Path, monkeypatch) -> None:
    clip = _clip(tmp_path / "x.mp4")
    monkeypatch.chdir(tmp_path)
    for name in ("-dash.mp4", "a:b.mp4", "çiçek ışığı.mp4"):
        os.link(clip, name)
        assert media.probe(name).width == 320


def test_programs_do_not_read_the_callers_input() -> None:
    r = subprocess.run(
        [sys.executable, "-c", "import sys; from eyecanndy import media; media.run(['cat']); print(sys.stdin.read())"],
        input="second.mp4",
        capture_output=True,
        text=True,
        check=True,
    )
    assert r.stdout.strip() == "second.mp4"


def test_program_output_may_hold_any_bytes() -> None:
    r = media.run([sys.executable, "-c", r"import sys; sys.stdout.buffer.write(b'caf\xe9')"])
    assert r.stdout.startswith("caf")


def test_missing_program_is_named(monkeypatch) -> None:
    monkeypatch.setenv("PATH", "/nonexistent")
    with pytest.raises(media.ToolMissing, match="ffmpeg and ffprobe not found on PATH"):
        media.require("ffmpeg", "ffprobe")
    with pytest.raises(media.ToolMissing, match="ffprobe not found"):
        media.run(["ffprobe", "-version"])


def test_filter_list_knows_the_installed_ffmpeg() -> None:
    assert {"scale", "overlay", "xfade", "ebur128"} <= media.filters()
    assert media.missing_filters(["scale", "no_such_filter"]) == ["no_such_filter"]


PATCHES = [(16, 16, 16), (64, 64, 64), (118, 118, 118), (180, 180, 180), (235, 235, 235), (200, 150, 120), (180, 40, 40), (40, 140, 60), (40, 70, 170), (128, 60, 128)]


def _hdr_tags(transfer: str) -> str:
    """What an iPhone writes into an HDR clip. As a filter: FFmpeg 8 ignores two of the four output options."""
    return f"setparams=range=tv:color_primaries=bt2020:color_trc={transfer}:colorspace=bt2020nc"


def test_files_say_which_colours_were_meant(tmp_path: Path) -> None:
    info = media.probe(_clip(tmp_path / "a.mp4", "-vf", media.BT709))
    assert (info.color_space, info.color_primaries, info.color_transfer, info.color_range) == ("bt709", "bt709", "bt709", "tv")


@pytest.mark.skipif(bool(media.missing_filters(["zscale", "tonemap"])), reason="this FFmpeg has no zscale")
@pytest.mark.parametrize("transfer", sorted(media.HDR_TRANSFERS))
def test_hdr_clips_become_normal_colours(tmp_path: Path, transfer: str) -> None:
    w, h = 640, 64
    img = np.zeros((h, w, 3), np.uint8)
    for i, c in enumerate(PATCHES):
        img[:, i * 64 : (i + 1) * 64] = c
    hdr = tmp_path / "hdr.mp4"
    to_hdr = (
        "zscale=min=gbr:rin=pc:pin=bt709:tin=iec61966-2-1:m=gbr:r=pc:p=bt709:t=linear:npl=203,format=gbrpf32le,"
        f"zscale=tin=linear:pin=bt709:p=bt2020:t={transfer}:m=bt2020nc:r=tv:npl=203,format=yuv420p10le,{_hdr_tags(transfer)}"
    )
    raw_in = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", "30", "-i", "-"]
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", *raw_in, "-vf", to_hdr, "-c:v", "libx264", "-qp", "0", str(hdr)], input=img.tobytes() * 3, check=True
    )
    info = media.probe(hdr)
    assert info.hdr == media.HDR_TRANSFERS[transfer]

    def shift(vf: str) -> float:
        to_rgb = f"{vf},scale=in_color_matrix=bt709:in_range=tv:out_range=pc,format=rgb24"
        cmd = ["ffmpeg", "-v", "error", "-i", str(hdr), "-vf", to_rgb, "-frames:v", "1", "-f", "rawvideo", "-"]
        raw = subprocess.run(cmd, capture_output=True, check=True).stdout
        got = np.frombuffer(raw, np.uint8).reshape(h, w, 3)
        return float(np.mean([np.abs(np.median(got[16:48, i * 64 + 16 : i * 64 + 48], axis=(0, 1)) - c).mean() for i, c in enumerate(PATCHES)]))

    converted, untouched = shift(media.sdr_filter(info)), shift("format=yuv420p")
    assert converted < 10
    assert untouched > 2 * converted, "without the conversion the colours are visibly wrong"


def test_hdr_without_the_filter_names_the_clip(tmp_path: Path, monkeypatch) -> None:
    clip = _clip(tmp_path / "iphone.mp4", "-vf", _hdr_tags("arib-std-b67"))
    monkeypatch.setattr(media, "filters", lambda: frozenset({"scale"}))
    with pytest.raises(UserError, match=r"iphone\.mp4 is an HDR clip \(HLG\)"):
        media.sdr_filter(media.probe(clip))


def test_cli_prints_one_line_for_a_mistake(monkeypatch, capsys) -> None:
    def fail(_rest):
        raise UserError("file not found: a.mp4")

    monkeypatch.setitem(cli.COMMANDS, "qc", cli.Command(fail, "check"))
    assert cli.main(["qc", "a.mp4"]) == 2
    err = capsys.readouterr().err
    assert err == "eyecanndy qc: file not found: a.mp4\n"


def test_cli_hides_the_trace_unless_asked(monkeypatch, capsys) -> None:
    def fail(_rest):
        raise ValueError("odd value")

    monkeypatch.setitem(cli.COMMANDS, "qc", cli.Command(fail, "check"))
    monkeypatch.delenv("EYECANNDY_DEBUG", raising=False)
    assert cli.main(["qc"]) == 2
    err = capsys.readouterr().err
    assert "ValueError: odd value" in err and "EYECANNDY_DEBUG=1" in err and "Traceback" not in err
    monkeypatch.setenv("EYECANNDY_DEBUG", "1")
    with pytest.raises(ValueError, match="odd value"):
        cli.main(["qc"])


def test_cli_version_and_help(capsys) -> None:
    assert cli.main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == f"eyecanndy {__version__}"
    assert cli.main(["--help"]) == 0
    out = capsys.readouterr().out
    for name, command in cli.COMMANDS.items():
        assert f"  {name} " in out and command.help in out
    assert cli.main(["comapre"]) == 2
    assert "compare" in capsys.readouterr().err


def test_ml_message_gives_a_command_that_works(monkeypatch) -> None:
    monkeypatch.setattr(preflight, "missing_ml", lambda: ["faster-whisper"])
    with pytest.raises(UserError, match="--broll") as exc:
        preflight.require_ml()
    assert "eyecanndy-studio[ml] @ git+https://" in str(exc.value) or "install.sh --ml" in str(exc.value)


def test_a_brief_is_only_read_from_its_labelled_lines() -> None:
    for text in ("Spring sale\nOak flooring in every room", "Headline: Bring breakfast fast", "CTA: Yorum yaz\nFeatures: live chat support"):
        d = atlas_bridge.parse_direction(text)
        assert not {"format", "transition", "widgets"} & d.keys(), text
    d = atlas_bridge.parse_direction("Format: ring\nTransition: fade\nWidgets: clock\nMood: happy")
    assert (d["format"], d["transition"], d["widgets"], d["unread"]) == ("ring", "fade", ["clock"], ["Mood: happy"])


def test_flags_win_over_the_brief_and_none_draws_no_transition() -> None:
    person = {"head_top": 346, "bottom": 1824, "cx": 540, "face_rows": [384, 806], "probe": 538}
    brief = atlas_bridge.parse_direction("Format: story\nTransition: whip")

    def plan(**explicit: str) -> dict:
        return autoplan.make_plan([], 60, 30.0, (1080, 1920), person, {}, cuts=[1.0], direction=brief, explicit=explicit)

    assert plan()["format"] == "story" and plan()["transitions"][0]["kind"] == "whip"
    assert plan(format="realtor_3d", transition="wipe")["format"] == "realtor_3d"
    assert plan(transition="wipe")["transitions"][0]["kind"] == "wipe"
    for quiet in ("none", "fade"):
        assert plan(transition=quiet)["transitions"] == []


def test_a_write_that_fails_leaves_the_older_file_and_says_why(tmp_path: Path) -> None:
    out = tmp_path / "final.mp4"
    out.write_bytes(b"the good one")
    with pytest.raises(UserError, match=r"writing final.mp4 failed: exit code 3"):
        media.write([sys.executable, "-c", "import sys; open(sys.argv[1], 'w').write('half'); raise SystemExit(3)"], out, "writing final.mp4")
    assert out.read_bytes() == b"the good one"
    media.write([sys.executable, "-c", "import sys; open(sys.argv[1], 'w').write('new')"], out, "writing final.mp4")
    assert out.read_bytes() == b"new"
    assert [p.name for p in tmp_path.iterdir()] == ["final.mp4"], "no half file stays"
