"""Tests for executable 83-effect atlas runner (`eyecanndy effect`) and enriched `eyecanndy atlas`."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest

from eyecanndy import __main__ as cli
from eyecanndy import effects, media, qc


def _make_video(
    path: Path, freq: int = 440, duration: float = 1.4, phase: float = 0.0, size: tuple[int, int] = (320, 180)
) -> None:
    w, h = size
    sw = max(64, (w // 2) // 2 * 2)
    sh = max(64, (h // 2) // 2 * 2)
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
                f"color=c=0x1e293b:s={sw}x{sh}:r=30:d={duration:g},format=yuv420p,"
                f"geq=lum='75+14*sin(2*PI*T*0.5+X/30+{phase:g})':cb=138:cr=118,scale={w}:{h}"
            ),
            "-f",
            "lavfi",
            "-i",
            f"aevalsrc=0.21*sin(2*PI*{freq}*t)|0.21*sin(2*PI*{freq}*t):s=48000:d={duration:g}",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
    )


def test_list_effects_covers_all_83_ffmpeg_routes() -> None:
    all_fx = effects.list_effects()
    assert len(all_fx) == 83
    singles = effects.list_effects(inputs="single")
    duals = effects.list_effects(inputs="dual")
    gens = effects.list_effects(inputs="generator")
    assert len(singles) + len(duals) + len(gens) == 83
    assert len(gens) == 1 and gens[0]["id"] == "title-card"


def test_cli_atlas_show_and_enriched_search(capsys) -> None:
    assert cli.main(["atlas", "show", "crash-zoom"]) == 0
    show_data = json.loads(capsys.readouterr().out)
    assert show_data["id"] == "crash-zoom"
    assert show_data["inputs"] == "single"
    assert show_data["ffmpeg"]

    assert cli.main(["atlas", "show", "nonexistent-tech-xyz"]) == 2
    capsys.readouterr()

    assert cli.main(["atlas", "search", "pedestal", "--limit", "5"]) == 0
    search_data = json.loads(capsys.readouterr().out)
    row = next(r for r in search_data["techniques"] if r["id"] == "pedestal")
    assert row["kinetik_effect"] == "parallax"
    assert row["has_web"] is True
    assert row["inputs"] is None


def test_apply_single_dual_and_generator_with_qc(tmp_path: Path) -> None:
    a = tmp_path / "a.mp4"
    b = tmp_path / "b.mp4"
    _make_video(a, 440, duration=1.4)
    _make_video(b, 550, duration=1.4)

    out_vig = tmp_path / "vignette.mp4"
    rc_vig = cli.main(["effect", "apply", "vignette", str(a), str(out_vig), "--qc"])
    assert rc_vig == 0 and out_vig.is_file()

    out_whip = tmp_path / "whip.mp4"
    res_whip = effects.apply_effect("whip-transition", a, out_whip, second=b, run_qc=True)
    assert res_whip["exit_code"] == 0, res_whip
    assert res_whip["adjusted_offset_s"] == pytest.approx(1.1, abs=0.01), "the first clip is shown to its end"


def test_a_title_card_needs_no_clip(tmp_path: Path, drawtext: None) -> None:
    out_title = tmp_path / "title.mp4"
    res_title = effects.apply_effect("title-card", None, out_title, text="Room 1: Patio", duration=1.2, run_qc=False)
    assert res_title["exit_code"] == 0 and out_title.is_file()
    qc_title = qc.audit_video(out_title, allow_silent=True)
    assert qc_title["video"]["width"] == 1080 and qc_title["gates"]["no_flash_hazard"] == "PASS"


def test_apply_effect_rejects_bad_inputs_overwrite_and_non_ffmpeg(tmp_path: Path) -> None:
    a = tmp_path / "clip.mp4"
    _make_video(a, 440, duration=1.0)

    # Same-file overwrite guard
    r_same = effects.apply_effect("vignette", a, a)
    assert r_same["exit_code"] == 2

    # URL rejection
    r_url = effects.apply_effect("vignette", Path("https://example.com/a.mp4"), tmp_path / "out.mp4")
    assert r_url["exit_code"] == 2

    # Control characters rejected in title-card text
    r_ctl = effects.apply_effect("title-card", None, tmp_path / "t.mp4", text="bad\nline")
    assert r_ctl["exit_code"] == 2

    # Dual effect requires --second
    r_nodual = effects.apply_effect("whip-transition", a, tmp_path / "d.mp4")
    assert r_nodual["exit_code"] == 2

    # Non-FFmpeg technique returns clear shooting/editing guidance and exit 2
    r_guide = effects.apply_effect("pedestal", a, tmp_path / "p.mp4")
    assert r_guide["exit_code"] == 2
    assert r_guide["status"] == "UNSUPPORTED_FFMPEG"
    assert r_guide["how_to_shoot"] and r_guide["kinetik_effect"] == "parallax"


def test_apply_effect_portrait_and_structured_errors(tmp_path: Path, monkeypatch) -> None:
    p1 = tmp_path / "p1.mp4"
    _make_video(p1, 440, duration=1.2, size=(180, 320))
    out_p = tmp_path / "port_vig.mp4"
    r_p = effects.apply_effect("vignette", p1, out_p, run_qc=True)
    assert r_p["exit_code"] == 0 and qc.audit_video(out_p)["video"]["width"] == 180

    # Non-finite timeout_s and mkdir OSError both return structured exit_code=2 JSON errors without exposing home dir
    for bad_t in (float("nan"), float("inf"), 0, -1):
        r_bad_t = effects.apply_effect("vignette", p1, tmp_path / "bad_t.mp4", timeout_s=bad_t)
        assert r_bad_t["exit_code"] == 2 and r_bad_t["status"] == "ERROR"

    monkeypatch.setattr(effects.Path, "home", classmethod(lambda cls: tmp_path))
    r_dry = effects.apply_effect("vignette", p1, tmp_path / "dry_home.mp4", dry_run=True)
    dry_json = json.dumps(r_dry)
    assert r_dry["exit_code"] == 0 and str(tmp_path) not in dry_json and "~/dry_home.mp4" in dry_json

    r_home_ok = effects.apply_effect("vignette", p1, tmp_path / "ok_home.mp4")
    ok_json = json.dumps(r_home_ok)
    assert r_home_ok["exit_code"] == 0 and str(tmp_path) not in ok_json and "~/ok_home.mp4" in ok_json

    blocked_parent = tmp_path / "regular_file_blocker"
    blocked_parent.write_text("x", encoding="utf-8")
    r_mkdir = effects.apply_effect("vignette", p1, blocked_parent / "out.mp4")
    mkdir_json = json.dumps(r_mkdir)
    assert r_mkdir["exit_code"] == 2 and r_mkdir["status"] == "ERROR"
    assert r_mkdir["error"].startswith("cannot write to ~/regular_file_blocker")
    assert str(tmp_path) not in mkdir_json


def _ff(*args: object) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True, stdin=subprocess.DEVNULL)


def _flat(path: Path, colour: str, *, tag: bool = True, box: str = "", seconds: float = 1, extra: tuple = ()) -> Path:
    """A clip of one colour, stored as HD cameras do (BT.709, tagged) or as an untagged small clip (BT.601)."""
    draw = f",drawbox=x=iw/3:y=ih/3:w=iw/3:h=ih:c={box}:t=fill" if box else ""
    matrix = "bt709" if tag else "bt601"
    look = f"color=c={colour}:s=320x180:r=30:d={seconds},format=gbrp{draw},scale=out_color_matrix={matrix}:out_range=tv,format=yuv420p"
    _ff("-f", "lavfi", "-i", look + (f",{media.BT709}" if tag else ""), "-crf", 6, *extra, path)
    return path


def _picture(path: Path, at: float = 0.4) -> np.ndarray:
    info, raw = media.probe(path), path.with_suffix(".rgb")
    _ff("-ss", at, "-i", path, "-frames:v", 1, "-vf", f"scale=in_color_matrix={info.matrix}:{effects.core.EXACT_COLOURS},format=rgb24", "-f", "rawvideo", raw)
    return np.fromfile(raw, "uint8").reshape(info.height, info.width, 3).astype(int)


@pytest.fixture
def drawtext() -> None:
    if "drawtext" not in media.filters():
        pytest.skip("this FFmpeg cannot draw text")


@pytest.fixture(scope="module")
def clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("clip") / "clip.mp4"
    _make_video(path, duration=1.0)
    return path


# --- colours ----------------------------------------------------------------------------------


def test_colours_stay_the_same_for_tagged_and_untagged_clips(tmp_path: Path) -> None:
    for tag in (True, False):
        src = _flat(tmp_path / f"{tag}.mp4", "0xC83C28", tag=tag)
        for fx in ("180-degree-rule", "echo-print", "motion-blur", "kaleidoscope"):  # in YUV, in RGB, and between
            out = tmp_path / f"{tag}-{fx}.mp4"
            assert effects.apply_effect(fx, src, out)["exit_code"] == 0
            assert np.abs(_picture(out)[90, 160] - (200, 60, 40)).max() <= 4, (tag, fx)
            assert media.probe(out).color_space == "bt709"


def test_an_hdr_clip_becomes_a_normal_one_and_the_result_says_so(tmp_path: Path) -> None:
    hdr = "setparams=range=tv:color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc"
    src = tmp_path / "phone.mp4"
    _ff("-f", "lavfi", "-i", f"testsrc2=s=320x180:r=30:d=0.5,format=yuv420p10le,{hdr}", "-c:v", "libx265", "-x265-params", "log-level=error", src)
    assert media.probe(src).hdr == "HLG"
    res = effects.apply_effect("vignette", src, tmp_path / "o.mp4")
    if media.missing_filters(media.HDR_FILTERS):
        assert res["exit_code"] == 2 and "phone.mp4 is an HDR clip" in res["error"] and not (tmp_path / "o.mp4").exists()
        return
    assert res["exit_code"] == 0
    info = media.probe(tmp_path / "o.mp4")
    assert (info.pix_fmt, info.color_transfer, info.color_primaries) == ("yuv420p", "bt709", "bt709")
    assert any("HDR" in w for w in res["warnings"])


# --- green screen -----------------------------------------------------------------------------


@pytest.mark.parametrize("fx", ["chroma-key", "creator-cutout-over-broll"])
def test_real_screens_key_cleanly(fx: str, tmp_path: Path) -> None:
    """Digital green, standard chroma green, painted walls, cloth in shade and blue: over red the screen must be gone."""
    red = _flat(tmp_path / "red.mp4", "0xC80000")

    def one(screen: str) -> str:
        person = _flat(tmp_path / f"{screen}.mp4", f"0x{screen}", box="0xC08060", tag=screen != "1E9E3C")
        out = tmp_path / f"{screen}-out.mp4"
        first, second = (person, red) if fx == "chroma-key" else (red, person)
        res = effects.apply_effect(fx, first, out, second=second)
        assert res["exit_code"] == 0, res
        see = _picture(out)
        x0, y0, w, h = (0, 0, 320, 180) if fx == "chroma-key" else (320 // 60, 180 - 60 - 320 // 60, 107, 60)
        left, middle = see[y0 + h // 2, x0 + w // 6], see[y0 + h * 4 // 5, x0 + w // 2]
        wrong = [f"{screen}: screen {left}"] if np.abs(left - (200, 0, 0)).max() > 8 else []
        return "".join(wrong + ([f"{screen}: person {middle}"] if np.abs(middle - (192, 128, 96)).max() > 10 else []))

    with ThreadPoolExecutor(4) as pool:
        assert not [w for w in pool.map(one, ("00FF00", "00B140", "1E9E3C", "3CB043", "4A9A4F", "0047BB")) if w]


def test_a_clip_without_a_screen_is_refused_and_a_swap_is_noticed(tmp_path: Path, clip: Path) -> None:
    green = _flat(tmp_path / "green.mp4", "0x00B140", box="0xC08060")
    swapped = effects.apply_effect("chroma-key", clip, tmp_path / "o.mp4", second=green)
    assert swapped["exit_code"] == 2 and "The screen is in green.mp4: swap the two clips" in swapped["error"]
    none = effects.apply_effect("chroma-key", clip, tmp_path / "o.mp4", second=clip)
    assert none["exit_code"] == 2 and "--key-color 00B140" in none["error"]
    named = effects.apply_effect("chroma-key", green, tmp_path / "o.mp4", second=clip, key_color="#00b140")
    assert named["exit_code"] == 0
    wrong = effects.apply_effect("chroma-key", green, tmp_path / "o.mp4", second=clip, key_color="green")
    assert wrong["exit_code"] == 2 and "--key-color" in wrong["error"]


# --- text -------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["50% OFF", "Don't stop", "a\\b: {x} %{pts};[c],='d'", "Çiğ köfte ŞIK İĞNE éàñ"])
def test_text_is_drawn_exactly_as_typed(text: str, tmp_path: Path, monkeypatch, drawtext: None) -> None:
    """The same letters read by FFmpeg from a file, where nothing has a special meaning, give the same picture."""
    out = tmp_path / "typed.mp4"
    res = effects.apply_effect("title-card", None, out, text=text, duration=0.5)
    assert res["exit_code"] == 0
    size, lines = effects._fit(text, 98, 1080 * 0.84, 4)
    graph = effects._text_filters("title-card", text, 1080, 1920, 0.5)
    for k, line in enumerate(lines):
        (tmp_path / f"{k}.txt").write_text(line, encoding="utf-8")
        assert f"text={effects._escape(line)}:" in graph
        graph = graph.replace(f"text={effects._escape(line)}:", f"textfile={k}.txt:", 1)
    assert ":text=" not in graph and size > 40
    monkeypatch.chdir(tmp_path)
    _ff("-f", "lavfi", "-i", "color=c=black:s=1080x1920:r=30:d=0.5", "-vf", f"{graph},format=yuv420p,{media.BT709}", "-crf", 18, "file.mp4")
    typed, read = _picture(out, 0.2), _picture(tmp_path / "file.mp4", 0.2)
    assert typed.max() > 230 and np.abs(typed - read).mean() < 0.5


@pytest.mark.parametrize("width", [1080, 854, 360])
def test_a_plain_picture_stays_plain_up_to_its_edges(width: int, tmp_path: Path) -> None:
    """FFmpeg 8.0 leaves 8 black columns, or bright specks, where it converts colours with its quick method."""
    src = tmp_path / "grey.mp4"
    _ff("-f", "lavfi", "-i", f"color=c=0x808080:s={width}x640:r=10:d=1", src)
    off = {}
    for fx in ("halation", "echo-print", "haze", "duotone", "thermal", "distortion", "slow-zoom", "stop-motion"):
        out = tmp_path / f"{fx}.mp4"
        assert effects.apply_effect(fx, src, out)["exit_code"] == 0
        see = _picture(out, 0.5)
        far = np.abs(see - np.median(see, axis=(0, 1))).max()
        if far > 12:
            off[fx] = int(far)
    assert not off


@pytest.mark.parametrize("size", [(640, 360), (360, 640)])
def test_long_text_stays_inside_the_picture(size: tuple[int, int], tmp_path: Path, drawtext: None) -> None:
    src = tmp_path / "black.mp4"
    _ff("-f", "lavfi", "-i", f"color=c=black:s={size[0]}x{size[1]}:r=30:d=2.5", src)
    text = "This is a longer chapter title that a real editor could type into this box, yes!"
    assert len(text) == 80
    for fx in effects.TEXT:
        out = tmp_path / f"{fx}.mp4"
        res = effects.apply_effect(fx, src, out, text=text if fx != "one-word-captions" else "Donaudampfschifffahrt")
        assert res["exit_code"] == 0, res
        see = _picture(out, 0.1).max(axis=2)
        assert see.max() > 150 and see.shape == (size[1], size[0]), "a title card takes the size of INPUT"
        rim = np.concatenate([see[:3].ravel(), see[-3:].ravel(), see[:, :3].ravel(), see[:, -3:].ravel()])
        assert rim.max() < 40, f"{fx} touches the edge"


def test_text_effects_ask_for_text_and_captions_follow_the_words(tmp_path: Path, clip: Path, drawtext: None) -> None:
    for fx in effects.TEXT:
        res = effects.apply_effect(fx, clip, tmp_path / "o.mp4")
        assert res["exit_code"] == 2 and "--text" in res["error"]
        assert effects.apply_effect(fx, clip, tmp_path / "o.mp4", dry_run=True)["exit_code"] == 0
    argv = effects.apply_effect("one-word-captions", clip, tmp_path / "o.mp4", text="NEW IN TOWN", dry_run=True)["argv"]
    graph = argv[argv.index("-filter_complex") + 1]
    assert [w in graph for w in ("text=NEW:", "text=IN:", "text=TOWN:", "SIMPLY")] == [True, True, True, False]
    assert "lt(t,1.000)" in graph, "three words share a clip of one second"
    for text, said in (("word " * 16, "too many"), ("日本", "cannot draw"), ("x" * 81, "limit is 80"), (" ", "empty")):
        res = effects.apply_effect("one-word-captions", clip, tmp_path / "o.mp4", text=text)
        assert res["exit_code"] == 2 and said in res["error"]


# --- what is refused, and what the message says ----------------------------------------------


@pytest.mark.parametrize(
    ("fx", "options", "named"),
    [
        ("vignette", {"text": "X"}, "--text"),
        ("vignette", {"duration": 2}, "--duration"),
        ("vignette", {"second": "self"}, "--second"),
        ("match-split", {"second": "self", "offset": 1}, "--offset"),
        ("wipe", {"second": "self", "key_color": "00FF00"}, "--key-color"),
    ],
)
def test_an_option_the_effect_cannot_use_is_named(fx: str, options: dict, named: str, tmp_path: Path, clip: Path) -> None:
    options = {k: clip if v == "self" else v for k, v in options.items()}
    res = effects.apply_effect(fx, clip, tmp_path / "o.mp4", **options)
    assert res["exit_code"] == 2 and res["error"] == f"{fx} does not use {named}"
    assert not (tmp_path / "o.mp4").exists()


def test_messages_name_the_thing_and_the_remedy(tmp_path: Path, clip: Path, capsys, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)

    def error(*args: object) -> str:
        assert cli.main(["effect", "apply", *map(str, args)]) == 2
        shown = capsys.readouterr()
        return json.loads(shown.out)["error"] if shown.out else shown.err

    assert "Close names: vignette" in error("vignete", clip, "o.mp4")
    assert "whip-transition" in error("Whip Pan", clip, "o.mp4"), "the entry without a recipe points to the effect that has one"
    assert "not a web address" in error("vignette", "https://example.com/a.mp4", "o.mp4")
    assert "not a web address" in error("vignette", clip, "https://example.com/o.mp4")
    assert "./-clip.mp4" in error("vignette", "-clip.mp4", "o.mp4")
    assert "file not found" in error("vignette", "nothing.mp4", "o.mp4")
    assert ".mp4" in error("vignette", clip, "o.txt")
    assert "twice as wide as high" in error("tiny-planet", clip, "o.mp4")
    assert "--second" in error("creator-cutout-over-broll", clip, "o.mp4")
    assert list(tmp_path.iterdir()) == [], "nothing was created, no folder called https: either"


def test_a_missing_filter_is_named_with_the_version_and_a_remedy(tmp_path: Path, clip: Path, monkeypatch) -> None:
    real = media.filters() | {"drawtext"}
    monkeypatch.setattr(media, "filters", lambda: real)
    assert effects.unavailable_here() == {}, "FFmpeg 6 and newer can run every effect, when it can draw text"
    monkeypatch.setattr(media, "filters", lambda: real - {"drawtext", "eq"})
    lacking = effects.unavailable_here()
    assert lacking["title-card"] == ["drawtext"] and lacking["bleach-bypass"] == ["eq"] and "vignette" not in lacking
    res = effects.apply_effect("title-card", None, tmp_path / "o.mp4", text="A")
    assert res["exit_code"] == 2
    assert all(part in res["error"] for part in ("drawtext", str(media.ffmpeg_version()), "Install a full FFmpeg"))


@pytest.mark.parametrize("fx", ["vignette", "whip-transition"])
def test_without_ffmpeg_there_is_one_clear_line(fx: str, tmp_path: Path, clip: Path, monkeypatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    media.filters.cache_clear()
    res = effects.apply_effect(fx, clip, tmp_path / "o.mp4", second=clip if "whip" in fx else None)
    media.filters.cache_clear()
    assert res["exit_code"] == 2 and "not found on PATH" in res["error"]


def test_a_clip_too_long_to_play_backwards_is_refused_before_the_memory_is_full() -> None:
    with pytest.raises(effects.EffectError, match="in memory"):
        effects._enough_memory("reverse-motion", 3840, 2160, 60 * 3600)
    effects._enough_memory("reverse-motion", 1080, 1920, 30 * 3)


# --- files ------------------------------------------------------------------------------------


def test_a_stopped_run_leaves_the_old_file_and_no_rubbish(tmp_path: Path, clip: Path) -> None:
    keep = tmp_path / "keep.mp4"
    keep.write_bytes(b"an older result")
    late = effects.apply_effect("vignette", clip, keep, timeout_s=0.01)
    assert late["exit_code"] == 2 and "--timeout" in late["error"] and "output_video" not in late
    broken = tmp_path / "cut-off.mp4"
    broken.write_bytes(clip.read_bytes()[:3000])
    assert effects.apply_effect("vignette", broken, keep)["exit_code"] == 2
    assert keep.read_bytes() == b"an older result"
    assert {p.name for p in tmp_path.iterdir()} == {"keep.mp4", "cut-off.mp4"}
    assert effects.apply_effect("vignette", clip, keep)["exit_code"] == 0
    assert media.probe(keep).width == 320, "a finished run replaces it"


def test_a_loop_over_a_file_list_keeps_its_list(tmp_path: Path, clip: Path) -> None:
    code = (
        "import sys; from eyecanndy import effects; "
        f"assert effects.apply_effect('chroma-key', {str(clip)!r}, 'o.mp4', second={str(clip)!r}, key_color='00FF00')['exit_code'] == 0; "
        "print(sys.stdin.read())"
    )
    env = os.environ | {"PYTHONPATH": str(Path(effects.__file__).parents[1])}
    r = subprocess.run([sys.executable, "-c", code], input="two.mp4\nthree.mp4\n", capture_output=True, text=True, cwd=tmp_path, env=env, check=False)
    assert r.stdout.split() == ["two.mp4", "three.mp4"], r.stderr


# --- time -------------------------------------------------------------------------------------


def test_transitions_show_all_of_the_first_clip_unless_told_otherwise(tmp_path: Path, clip: Path) -> None:
    long = tmp_path / "long.mp4"
    _make_video(long, duration=4.0)
    res = effects.apply_effect("cross-dissolve", long, tmp_path / "all.mp4", second=clip)
    assert res["adjusted_offset_s"] == 3.5 and res["output_video"]["duration_s"] == pytest.approx(4.5, abs=0.05)
    assert res["warnings"] == []
    cut = effects.apply_effect("cross-dissolve", long, tmp_path / "cut.mp4", second=clip, offset=1)
    assert cut["output_video"]["duration_s"] == pytest.approx(2, abs=0.05) and "last 2.50 s" in cut["warnings"][0]
    late = effects.apply_effect("cross-dissolve", long, tmp_path / "late.mp4", second=clip, offset=9)
    assert late["adjusted_offset_s"] == 3.5 and "too late" in late["warnings"][0]


def test_a_shorter_second_clip_is_held_and_reported(tmp_path: Path, clip: Path) -> None:
    long = tmp_path / "long.mp4"
    _make_video(long, duration=2.0)
    for fx in ("split-screen", "double-exposure", "masking", "screen-in-screen"):
        res = effects.apply_effect(fx, long, tmp_path / f"{fx}.mp4", second=clip)
        assert res["output_video"]["duration_s"] == pytest.approx(2, abs=0.05)
        assert any("last 1.00 s" in w for w in res["warnings"])
        longer = effects.apply_effect(fx, clip, tmp_path / f"{fx}2.mp4", second=long)
        assert longer["output_video"]["duration_s"] == pytest.approx(1, abs=0.05)


def test_a_flash_and_its_beep_stay_together(tmp_path: Path) -> None:
    """The picture is white and the sound is on from 1.0 to 1.2 s. Wherever an effect moves one, it moves the other."""
    src = tmp_path / "clap.mp4"
    _ff(
        "-f", "lavfi", "-i", "color=c=black:s=160x90:r=60:d=2,drawbox=c=white:t=fill:enable='between(t,0.99,1.19)'",
        "-f", "lavfi", "-i", "aevalsrc='0.5*sin(2*PI*800*t)*between(t,1,1.2)':s=48000:d=2", "-c:a", "aac", src,
    )  # fmt: skip

    def one(fx: str) -> str:
        out = tmp_path / f"{fx}.mp4"
        assert effects.apply_effect(fx, src, out)["exit_code"] == 0
        pic, snd = out.with_suffix(".v"), out.with_suffix(".s")
        _ff("-i", out, "-map", "0:v", "-vf", "scale=1:1:flags=area,format=gray", "-f", "rawvideo", pic, "-map", "0:a", "-ac", 1, "-ar", 6000, "-f", "s16le", snd)
        lit = np.flatnonzero(np.fromfile(pic, "uint8") > 90)
        loud = np.flatnonzero(np.abs(np.fromfile(snd, "<i2")) > 4000)
        seen, heard = (lit[0] / 60, lit[-1] / 60), (loud[0] / 6000, loud[-1] / 6000)
        return "" if max(abs(a - b) for a, b in zip(seen, heard, strict=True)) < 0.12 else f"{fx}: seen {seen}, heard {heard}"

    timed = ("slow-zoom", "ken-burns", *effects.RETIMED, "freeze-frame", "stutter")
    with ThreadPoolExecutor(4) as pool:
        assert not [w for w in pool.map(one, timed) if w]


# --- the check --------------------------------------------------------------------------------


def test_the_effect_and_the_check_are_reported_apart(tmp_path: Path, capsys) -> None:
    quiet = tmp_path / "quiet.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=2", "-f", "lavfi", "-i", "sine=f=300:d=2", "-af", "volume=-20dB", "-c:a", "aac", quiet)
    assert cli.main(["effect", "apply", "vignette", str(quiet), str(tmp_path / "o.mp4"), "--qc"]) == 1
    res = json.loads(capsys.readouterr().out)
    assert (res["status"], res["effect_status"]) == ("FAIL", "PASS")
    assert "loudness" in res["warnings"][-1] and (tmp_path / "o.mp4").is_file()


def test_the_list_says_what_each_effect_needs() -> None:
    rows = {r["id"]: r for r in effects.list_effects()}
    assert rows["chroma-key"]["needs"] == ["a second clip", "a green or blue screen behind the person in INPUT"]
    assert rows["tiny-planet"]["needs"] == ["360-degree footage, twice as wide as high"]
    assert rows["title-card"]["needs"] == ["text"] and rows["vignette"]["needs"] == []
    assert rows["timelapse"]["sound"] == "dropped" and rows["180-degree-rule"]["note"].startswith("Mirrors")
    assert set(effects.NOTES) <= set(rows)


def test_a_whip_between_two_grey_clips_stays_grey(tmp_path: Path) -> None:
    """FFmpeg 6 takes one column from beside the picture when the slide starts, and the blur made a green bar of it."""
    grey = tmp_path / "grey.mp4"
    _ff("-f", "lavfi", "-i", f"color=c=0x808080:s=360x640:r=30:d=1,format=yuv420p,{media.BT709}", "-crf", 6, grey)
    assert effects.apply_effect("whip-transition", grey, tmp_path / "o.mp4", second=grey)["exit_code"] == 0
    raw = tmp_path / "o.rgb"
    _ff("-i", tmp_path / "o.mp4", "-f", "rawvideo", "-pix_fmt", "rgb24", raw)
    assert np.abs(np.fromfile(raw, "uint8").astype(int) - 128).max() <= 4
