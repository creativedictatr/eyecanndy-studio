"""The autoedit job from the first check to the receipt: what it reuses, refuses, reports and asks."""

from __future__ import annotations

import html
import itertools
import json
import re
import shlex
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageStat

from eyecanndy import __main__ as cli
from eyecanndy import (
    autoedit,
    autoplan,
    interchange,
    media,
    music,
    opportunities,
    preflight,
)
from eyecanndy import prep as prep_mod
from eyecanndy.errors import UserError

PROFILE = Path(autoedit.__file__).resolve().parent / "styles" / "profile.json"
WORDS = [{"w": "Build", "t0": 0.05, "t1": 0.25}, {"w": "Verified", "t0": 0.30, "t1": 0.55}]


def _ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *args], check=True)


def _clip(path: Path, color: str = "0x402020", dur: float = 1.0, rate: str = "30", size: str = "180x320", sound: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tone = ["-f", "lavfi", "-i", f"sine=f=440:r=48000:d={dur}", "-c:a", "aac", "-shortest"] if sound else []
    src = f"color=c={color}:s={size}:r={rate}:d={dur},noise=alls=6:allf=t"
    _ff("-f", "lavfi", "-i", src, *tone, "-pix_fmt", "yuv420p", str(path))
    return path


def _tone(path: Path, level: str = "0dB", dur: float = 3.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ff("-f", "lavfi", "-i", f"sine=f=330:r=48000:d={dur}", "-af", f"volume={level}", str(path))
    return path


def _mean(png: Path) -> list[int]:
    return [round(v) for v in ImageStat.Stat(Image.open(png).convert("RGB")).mean]


@pytest.fixture
def no_browser(monkeypatch):
    """Stills without Chromium: the prepared frame itself stands for the picture."""

    def frames(work, plan_path, times, out_dir, prefix="still", notes=None):
        fps = json.loads(Path(plan_path).read_text(encoding="utf-8"))["fps"]
        files = sorted((Path(work) / "frames").glob("*.png"))
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        out = []
        for k, t in enumerate(times, start=1):
            out.append(Path(out_dir) / f"{prefix}_{k:02d}_{t:.2f}s.png")
            shutil.copy2(files[min(len(files) - 1, round(t * fps))], out[-1])
        return out

    monkeypatch.setattr(preflight, "require_renderer", lambda: None)
    monkeypatch.setattr(autoedit.still, "still_batch", frames)


@pytest.fixture
def speech(monkeypatch):
    """Stand-ins for speech recognition and the person cut-out. `calls` holds what they were given."""
    calls: dict = {"prep": 0, "words": [dict(w) for w in WORDS]}

    def transcribe(src, model_name=None, pcm=None, language=None):
        calls.update(model=model_name, language=language, pcm=pcm)
        return autoedit.Transcript(calls["words"], model=model_name or "small", language=language or "en")

    def prep(src, work, start, end, size, crop, fc, whisper=None, matte_model=None, language=None, fps=30.0, words=None):
        calls["prep"] += 1
        calls.update(prep_words=words)
        w, h = (int(v) for v in size.split("x"))
        matte = Image.new("L", (w, h), 0)
        ImageDraw.Draw(matte).rectangle([w // 4, h // 4, w - w // 4, h - 10], fill=255)
        for sub in ("frames", "matte"):
            (work / sub).mkdir(parents=True, exist_ok=True)
        for i in range(1, round((end - start) * fps) + 1):
            Image.new("RGB", (w, h), (30, 50, 80)).save(work / "frames" / f"{i:05d}.png")
            matte.save(work / "matte" / f"{i:05d}.png")
        (work / "prep_receipt.json").write_text(json.dumps({"fps": fps, "warnings": ["a remark of the preparation"]}), encoding="utf-8")

    monkeypatch.setattr(autoedit, "transcribe", transcribe)
    monkeypatch.setattr(prep_mod, "prep", prep)
    monkeypatch.setattr(autoedit, "face_boxes", lambda work, n: ({"measured": False}, None))
    return calls


def _run(raw: Path, out: Path, **kw) -> dict:
    args = {"start": 0.0, "end": None, "size": "180x320", "profile_path": PROFILE, "rounds": 1, "fmt": "story", "stills_only": True, "broll": True, **kw}
    return autoedit.run(raw, out, **args)


# Reuse of prepared frames


def test_prepared_frames_belong_to_one_clip_window_and_size(tmp_path: Path, no_browser, monkeypatch) -> None:
    red, blue = _clip(tmp_path / "red.mp4", "0x902020"), _clip(tmp_path / "blue.mp4", "0x202090")
    out = tmp_path / "out"
    real, runs = prep_mod.prep, []
    monkeypatch.setattr(prep_mod, "prep", lambda *a, **k: (runs.append(1), real(*a, **k))[1])
    frame = out / "work" / "frames" / "00010.png"

    _run(red, out)
    r, _, b = _mean(frame)
    assert r > b + 60
    _run(red, out)
    assert len(runs) == 1, "the same clip with the same options is prepared once"

    _run(blue, out)
    r, _, b = _mean(frame)
    assert b > r + 60, "the second clip must not show the first one"
    assert len(runs) == 2

    _run(blue, out, size="200x320")
    assert Image.open(frame).size == (200, 320)
    _run(blue, out, size="200x320", start=0.2)
    assert len(runs) == 4

    # A run that was stopped half way leaves no key, so its frames are not trusted.
    (out / "work" / autoedit.SOURCE_KEY).unlink()
    _run(blue, out, size="200x320", start=0.2)
    assert len(runs) == 5


def test_a_regraded_clip_with_the_same_words_is_prepared_again(tmp_path: Path, no_browser, speech) -> None:
    out = tmp_path / "out"
    _run(_clip(tmp_path / "a.mp4", "0x902020", sound=True), out, broll=False)
    (out / "work" / "faces.json").write_text('{"schema": "old clip"}', encoding="utf-8")
    _run(_clip(tmp_path / "b.mp4", "0x202090", sound=True), out, broll=False)
    assert speech["prep"] == 2
    assert not (out / "work" / "faces.json").exists(), "faces of the old clip must not steer the new one"


# Checks before any work


def test_every_mistake_is_one_line_before_any_work(tmp_path: Path, no_browser, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    clip = str(_clip(tmp_path / "clip.mp4"))
    (tmp_path / "text.mp4").write_text("no video", encoding="utf-8")
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    (tmp_path / "list.json").write_text("[]", encoding="utf-8")
    (tmp_path / "latin.md").write_bytes("Headline: Çeşme\n".encode("iso-8859-9"))
    (tmp_path / "file").write_text("x", encoding="utf-8")
    (tmp_path / "nomusic.md").write_text("Music: gone.mp3\n", encoding="utf-8")
    cases = [
        (["nofile.mp4", "o"], "file not found: nofile.mp4"),
        (["text.mp4", "o"], "not a readable video: text.mp4"),
        ([clip, "o", "--size", "abc"], "size"),
        ([clip, "o", "--size", "1080"], "size"),
        ([clip, "o", "--size", "181x321"], "even"),
        ([clip, "o", "--size", "64x64"], "128"),
        ([clip, "o", "--start", "99"], "--start"),
        ([clip, "o", "--start", "-1"], "--start"),
        ([clip, "o", "--start", "nan"], "--start"),
        ([clip, "o", "--start", "0.5", "--end", "0.2"], "--end"),
        ([clip, "o", "--end", "0"], "--end"),
        ([clip, "o", "--start", "0.9"], "0.4 s"),
        ([clip, "o", "--rounds", "0"], "--rounds"),
        ([clip, "o", "--yon", "missing.md"], "direction file not found: missing.md"),
        ([clip, "o", "--yon", "latin.md"], "UTF-8"),
        ([clip, "o", "--yon", "nomusic.md"], "music track not found: gone.mp3"),
        ([clip, "o", "--card", "none.json"], "not found: none.json"),
        ([clip, "o", "--card", "list.json"], "list.json"),
        ([clip, "o", "--profile", "bad.json"], "bad.json"),
        ([clip, "o", "--music", "gone.mp3"], "music track not found: gone.mp3"),
        ([clip, "o", "--music", "https://example.com/a.mp3"], "local"),
        ([clip, "o", "--music", clip], "no sound"),
        ([clip, "file"], "output folder"),
    ]
    for argv, says in cases:
        assert cli.main(["autoedit", *argv, "--broll", "--stills-only"]) == 2, argv
        err = capsys.readouterr().err
        assert err.count("\n") == 1 and "Traceback" not in err, (argv, err)
        assert says in err, (argv, err)
    assert not (tmp_path / "o" / "raw_window.mp4").exists()


def test_missing_programs_and_parts_are_named_before_any_work(tmp_path: Path, monkeypatch, capsys) -> None:
    clip, out = _clip(tmp_path / "clip.mp4", sound=True), tmp_path / "o"
    monkeypatch.setattr(preflight, "require_renderer", lambda: None)
    monkeypatch.setattr(preflight, "missing_ml", lambda: ["faster-whisper", "rembg"])
    assert cli.main(["autoedit", str(clip), str(out)]) == 2
    err = capsys.readouterr().err
    assert "faster-whisper" in err and "--broll" in err and "install" in err.lower()

    def no_browser() -> None:
        raise UserError("Drawing graphics is not possible yet: Playwright is not installed.")

    monkeypatch.setattr(preflight, "require_renderer", no_browser)
    assert cli.main(["autoedit", str(clip), str(out), "--broll"]) == 2
    assert "Playwright" in capsys.readouterr().err
    assert not (out / "raw_window.mp4").exists()


def test_speech_edit_of_a_clip_without_sound_or_words(tmp_path: Path, no_browser, speech) -> None:
    with pytest.raises(UserError, match=r"silent\.mp4 has no sound.*--broll"):
        _run(_clip(tmp_path / "silent.mp4"), tmp_path / "o", broll=False)
    speech["words"] = []
    with pytest.raises(UserError, match=r"no speech.*--broll"):
        _run(_clip(tmp_path / "hum.mp4", sound=True), tmp_path / "o", broll=False)


def test_a_result_of_the_same_folder_is_not_edited_over_itself(tmp_path: Path, no_browser) -> None:
    out = tmp_path / "out"
    mine = _clip(out / "out_r0.mp4")
    before = mine.read_bytes()
    with pytest.raises(UserError, match="another output folder"):
        _run(mine, out, stills_only=False)
    assert mine.read_bytes() == before


def test_unknown_niche_is_refused(capsys) -> None:
    for argv in (["--suggest", "bogus"], ["a.mp4", "o", "--niche", "bogus"]):
        with pytest.raises(SystemExit) as stop:
            autoedit.main(argv)
        assert stop.value.code == 2
        err = capsys.readouterr().err
        assert "realtor" in err and "usage: eyecanndy autoedit" in err


# Choices: flag, then brief, then default


def test_flags_win_over_the_brief(tmp_path: Path, no_browser) -> None:
    clip, brief = _clip(tmp_path / "clip.mp4"), tmp_path / "yon.md"
    brief.write_text("Format: realtor_3d\nTransition: whip\nHeadline: Sea Villa\n", encoding="utf-8")

    def plan(**kw) -> dict:
        rec = _run(clip, tmp_path / "out", direction_path=brief, cuts_override=[0.5], **kw)
        return json.loads(Path(rec["plan"]).read_text(encoding="utf-8")) | {"named": rec["profile"]["format"]}

    p = plan(fmt=None)
    assert p["format"] == p["named"] == "realtor_3d" and [t["kind"] for t in p["transitions"]] == ["whip"]
    p = plan(fmt="story", transition="none")
    assert p["format"] == p["named"] == "story" and p["transitions"] == []


def test_the_command_takes_preset_and_size_from_the_brief(tmp_path: Path, no_browser, monkeypatch, capsys) -> None:
    wide = _run(_clip(tmp_path / "clip.mp4", dur=0.5), tmp_path / "out", fmt="podcast_16x9", size=None)
    plan = json.loads(Path(wide["plan"]).read_text(encoding="utf-8"))
    assert plan["size"] == [1920, 1080], "without a size the preset decides"
    seen: list = []
    monkeypatch.setattr(autoedit, "run", lambda *a, **k: (seen.append(a), {"status": "STILLS_READY"})[1])
    brief = tmp_path / "yon.md"
    brief.write_text("Format: podcast_16x9\n", encoding="utf-8")
    assert autoedit.main(["c.mp4", "o", "--yon", str(brief), "--broll"]) == 0
    assert autoedit.main(["c.mp4", "o", "--yon", str(brief), "--broll", "--format", "story"]) == 0
    assert autoedit.main(["c.mp4", "o", "--niche", "podcaster", "--broll"]) == 0
    assert autoedit.main(["c.mp4", "o", "--broll", "--size", "200x320"]) == 0
    capsys.readouterr()
    assert [(a[4], a[7]) for a in seen] == [(None, "podcast_16x9"), (None, "story"), (None, "podcast_16x9"), ("200x320", "kinetic")]


def test_speech_options_reach_the_recognition_and_the_receipt(tmp_path: Path, no_browser, speech) -> None:
    clip = _clip(tmp_path / "a.mp4", sound=True)
    rec = _run(clip, tmp_path / "out", broll=False, whisper="medium", language="tr")
    assert (speech["model"], speech["language"]) == ("medium", "tr")
    assert [w["w"] for w in speech["prep_words"]] == ["Build", "Verified"], "the preparation does not listen a second time"
    assert rec["speech"] == {"model": "medium", "language": "tr", "words": 2}
    assert "a remark of the preparation" in rec["warnings"]


def test_transcribe_uses_a_model_that_knows_the_language(monkeypatch) -> None:
    made: list = []

    class Model:
        def __init__(self, name, device=None, compute_type=None):
            self.name = name

        def transcribe(self, audio, word_timestamps, language=None):
            made.append((self.name, language))
            if language == "xx":
                raise ValueError("'xx' is not a valid language code (accepted language codes: af, am)")
            word = types.SimpleNamespace(word=" Merhaba", start=0.1, end=0.5)
            return iter([types.SimpleNamespace(words=[word])]), types.SimpleNamespace(language=language or "tr")

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Model))
    monkeypatch.setattr(preflight, "missing_ml", list)
    settings = {"whisper": {"model": "base.en", "device": "cpu", "compute_type": "int8"}}
    monkeypatch.setattr(autoedit.station, "load", lambda: settings)
    pcm = b"\0" * 64

    heard = autoedit.transcribe(Path("a.mp4"), pcm=pcm, language="tr")
    assert (heard.model, heard.language, [w["w"] for w in heard]) == ("base", "tr", ["Merhaba"])
    assert autoedit.transcribe(Path("a.mp4"), pcm=pcm).model == "base.en"
    assert autoedit.transcribe(Path("a.mp4"), "small", pcm=pcm).language == "tr"
    with pytest.raises(UserError, match=r"small\.en.*English.*--whisper small"):
        autoedit.transcribe(Path("a.mp4"), "small.en", pcm=pcm, language="tr")
    with pytest.raises(UserError, match="not a valid language code"):
        autoedit.transcribe(Path("a.mp4"), "small", pcm=pcm, language="xx")
    assert made == [("base", "tr"), ("base.en", None), ("small", None), ("small", "xx")]


def test_an_english_only_default_model_is_mentioned(tmp_path: Path, no_browser, speech, monkeypatch) -> None:
    clip = _clip(tmp_path / "a.mp4", sound=True)
    monkeypatch.setattr(autoedit, "transcribe", lambda *a, **k: autoedit.Transcript(WORDS, model="base.en", language="en"))
    said = [w for w in _run(clip, tmp_path / "out", broll=False)["warnings"] if "base.en" in w]
    assert len(said) == 1 and "--language" in said[0]
    assert not [w for w in _run(clip, tmp_path / "out", broll=False, whisper="base.en")["warnings"] if "base.en" in w]


# Colour, sound and private data of the recording


def test_hdr_footage_is_converted_and_the_receipt_says_so(tmp_path: Path, no_browser) -> None:
    clip = tmp_path / "phone.mp4"
    # Limited-range code 721 is the HLG signal 0.75, the level of white paper. Unconverted it is a mid grey.
    hlg = "setparams=range=tv:color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc"
    _ff("-f", "lavfi", "-i", f"color=c=gray:s=180x320:r=30:d=0.6,format=yuv420p10le,geq=lum=721:cb=512:cr=512,{hlg}", "-c:v", "libx264", str(clip))
    if media.missing_filters(media.HDR_FILTERS):
        with pytest.raises(UserError, match="phone.mp4 is an HDR clip .* cannot convert it"):
            _run(clip, tmp_path / "out")
        return
    rec = _run(clip, tmp_path / "out")
    assert min(_mean(tmp_path / "out" / "work" / "frames" / "00005.png")) > 220
    window = media.probe(tmp_path / "out" / "raw_window.mp4")
    assert (window.color_transfer, window.color_space, window.pix_fmt) == ("bt709", "bt709", "yuv420p")
    assert [w for w in rec["warnings"] if "HDR" in w and "phone.mp4" in w]


def test_rotated_odd_sized_and_untagged_clips_keep_shape_and_colour(tmp_path: Path, no_browser) -> None:
    flat = tmp_path / "flat.mp4"
    _ff("-f", "lavfi", "-i", "color=c=0x20a040:s=320x180:r=30000/1001:d=0.6,scale=out_color_matrix=bt601,format=yuv420p", str(flat))
    turned = tmp_path / "turned.mp4"
    _ff("-display_rotation", "90", "-i", str(flat), "-c", "copy", str(turned))
    _run(turned, tmp_path / "out")
    window = media.probe(tmp_path / "out" / "raw_window.mp4")
    assert (window.width, window.height, window.rotation, window.rate_arg) == (180, 320, 0, "30000/1001")
    got = _mean(tmp_path / "out" / "work" / "frames" / "00005.png")
    assert max(abs(a - b) for a, b in zip(got, (0x20, 0xA0, 0x40), strict=True)) <= 6, got

    odd = tmp_path / "odd.mkv"
    _ff("-f", "lavfi", "-i", "testsrc2=s=181x321:r=30:d=0.6", "-c:v", "ffv1", "-pix_fmt", "yuv444p", str(odd))
    assert _run(odd, tmp_path / "odd_out")["status"] == "STILLS_READY"


def _onset(src: Path, tmp_path: Path) -> float:
    """Second at which the tone starts, counted from the first sample a player gets."""
    import numpy as np

    raw = tmp_path / "sound.raw"
    _ff("-i", str(src), "-map", "0:a:0", "-f", "f32le", "-ac", "1", "-ar", "16000", str(raw))
    return float(np.argmax(np.abs(np.fromfile(raw, dtype=np.float32)) > 0.02)) / 16000


def test_sound_that_starts_late_keeps_its_place(tmp_path: Path, no_browser) -> None:
    import numpy as np

    clip = tmp_path / "late.mp4"
    _ff("-f", "lavfi", "-i", "color=c=gray:s=180x320:r=30:d=1.5", "-itsoffset", "0.5", "-f", "lavfi", "-i", "sine=f=440:r=48000:d=1", "-c:a", "aac", "-pix_fmt", "yuv420p", str(clip))
    heard = np.frombuffer(autoedit.pcm16k(clip), dtype=np.float32)
    assert abs(np.argmax(np.abs(heard) > 0.02) / 16000 - 0.5) < 0.05
    heard = np.frombuffer(autoedit.pcm16k(clip, 0.3, 1.2), dtype=np.float32)
    assert abs(np.argmax(np.abs(heard) > 0.02) / 16000 - 0.2) < 0.05
    assert abs(len(heard) / 16000 - 0.9) < 0.06
    _run(clip, tmp_path / "out")
    assert abs(_onset(tmp_path / "out" / "cut.mp4", tmp_path) - 0.5) < 0.05, "lips and voice must stay together"


def test_a_picture_that_starts_late_keeps_its_place(tmp_path: Path, no_browser) -> None:
    clip, flash = tmp_path / "late.mp4", "color=c=black:s=180x320:r=30:d=1,drawbox=c=white:t=fill:enable='gte(t,0.2)'"
    _ff("-itsoffset", "0.5", "-f", "lavfi", "-i", flash, "-f", "lavfi", "-i", "sine=f=440:r=48000:d=1.5", "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-pix_fmt", "yuv420p", str(clip))
    _run(clip, tmp_path / "out")
    frames = sorted((tmp_path / "out" / "work" / "frames").glob("*.png"))
    white = next(k for k, f in enumerate(frames) if _mean(f)[0] > 128)
    assert abs(white / 30 - 0.7) < 0.05 and len(frames) == 45


def test_the_place_of_recording_stays_in_the_recording(tmp_path: Path, no_browser) -> None:
    def tags(path: Path) -> str:
        return subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags:stream_tags", "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout

    clip = tmp_path / "gps.mp4"
    _ff("-i", str(_clip(tmp_path / "a.mp4")), "-c", "copy", "-metadata", "location=+10.5000+020.2500/", str(clip))
    assert "+10.5" in tags(clip)
    _run(clip, tmp_path / "out")
    for made in ("raw_window.mp4", "cut.mp4"):
        assert "+10.5" not in tags(tmp_path / "out" / made)


# Music


def test_music_values() -> None:
    assert music.resolve(None) is music.resolve("") is music.resolve(" None ") is None
    assert music.resolve("Synth") == "synth"


def test_music_of_a_brief_is_looked_up_next_to_it(tmp_path: Path, no_browser, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    clip = _clip(tmp_path / "clip.mp4")
    brief = tmp_path / "job" / "yon.md"
    brief.parent.mkdir()
    brief.write_text("Music: music/bed.wav\n", encoding="utf-8")
    near, here = _tone(tmp_path / "job" / "music" / "bed.wav"), _tone(tmp_path / "music" / "bed.wav")
    rec = _run(clip, tmp_path / "out", direction_path=brief)
    assert rec["music"]["src"] == str(near) == json.loads(Path(rec["plan"]).read_text(encoding="utf-8"))["music"]["src"]
    near.unlink()
    assert _run(clip, tmp_path / "out", direction_path=brief)["music"]["src"] == str(here)
    assert _run(clip, tmp_path / "out", direction_path=brief, music_src="none").get("music") is None
    here.unlink()
    with pytest.raises(UserError, match=r"music track not found: music/bed\.wav"):
        _run(clip, tmp_path / "out", direction_path=brief)


def test_quiet_and_short_music_give_a_warning(tmp_path: Path, no_browser) -> None:
    clip = _clip(tmp_path / "clip.mp4", dur=1.2)
    for name, level in (("quiet.wav", "-55dB"), ("nothing.wav", "-200dB")):
        rec = _run(clip, tmp_path / "out", music_src=str(_tone(tmp_path / name, level)))
        said = [w for w in rec["warnings"] if name in w]
        assert len(said) == 1 and "LUFS" in said[0], rec["warnings"]
    rec = _run(clip, tmp_path / "out", music_src=str(_tone(tmp_path / "short.wav", dur=0.7)))
    assert [w for w in rec["warnings"] if "short.wav" in w and "0.5 s" in w], rec["warnings"]
    rec = _run(clip, tmp_path / "out", music_src=str(_tone(tmp_path / "good.wav")))
    assert not [w for w in rec["warnings"] if "good.wav" in w]
    assert -30 < rec["music"]["loudness_lufs"] < -5


# What the result says


def test_a_plan_without_graphics_gives_a_warning(tmp_path: Path, no_browser) -> None:
    clip = _clip(tmp_path / "clip.mp4")
    said = [w for w in _run(clip, tmp_path / "out", fmt="kinetic")["warnings"] if "no graphics" in w.lower()]
    assert len(said) == 1 and "kinetic" in said[0] and "with a brief" in said[0]
    brief = tmp_path / "listing.md"
    brief.write_text("Headline: Sea Villa\nPrice: $420,000\n", encoding="utf-8")
    rec = _run(clip, tmp_path / "out", fmt="realtor_3d", direction_path=brief)
    assert not [w for w in rec["warnings"] if "no graphics" in w.lower()]


def test_unread_lines_and_plan_warnings_reach_the_result(tmp_path: Path, no_browser, monkeypatch, capsys) -> None:
    real = autoplan.make_plan
    monkeypatch.setattr(autoplan, "make_plan", lambda *a, **k: {**real(*a, **k), "warnings": ["Floor is not shown."]})
    brief = tmp_path / "yon.md"
    brief.write_text("Format: hologram\nHeadline: Sea Villa\n", encoding="utf-8")
    argv = [str(_clip(tmp_path / "clip.mp4")), str(tmp_path / "out"), "--broll", "--stills-only", "--size", "180x320", "--yon", str(brief)]
    assert autoedit.main(argv) == 0
    said = json.loads(capsys.readouterr().out)["warnings"]
    assert [w for w in said if "Format: hologram" in w]
    assert "Floor is not shown." in said
    receipt = json.loads((tmp_path / "out" / "autoedit_receipt.json").read_text(encoding="utf-8"))
    assert receipt["warnings"] == said


def test_removed_speech_is_reported(tmp_path: Path, no_browser, speech, monkeypatch) -> None:
    real = autoedit.autocut.cut_plan
    gone = [{"t0": 0.1, "t1": 0.4, "why": "earlier take", "text": "The first house"}]
    monkeypatch.setattr(autoedit.autocut, "cut_plan", lambda *a, **k: {**real(*a, **k), "dropped": gone})
    rec = _run(_clip(tmp_path / "a.mp4", sound=True), tmp_path / "out", broll=False)
    assert [w for w in rec["warnings"] if "The first house" in w and "earlier take" in w]


def test_only_files_that_exist_are_named(tmp_path: Path, no_browser, monkeypatch) -> None:
    monkeypatch.setattr(autoedit, "build", lambda work, plan, out, **k: (shutil.copy2(work / "base.mp4", out), {"status": "OFFLINE_VERIFIED", "gates": {}, "warnings": []})[1])
    clip, out = _clip(tmp_path / "clip.mp4"), tmp_path / "out"
    rec = _run(clip, out, stills_only=False)
    assert rec["handoff"] == ["cut.edl", "cut.fcpxml", "cut.otio"] and Path(rec["output"]).is_file()
    monkeypatch.setattr(interchange, "write_all", lambda *a, **k: [])
    rec = _run(clip, out, stills_only=False)
    assert rec["handoff"] == [] and not list(out.glob("cut.[efo]*")), "files of an older cut must not stay behind"


def test_a_failed_build_gives_the_reasons_first(tmp_path: Path, no_browser, monkeypatch, capsys) -> None:
    reasons = ["headline: image not found or escapes plan dir: logo.png"]
    monkeypatch.setattr(autoedit, "build", lambda *a, **k: {"status": "FAIL", "plan_errors": reasons, "gates": {"plan_valid": "FAIL"}, "warnings": []})
    out = tmp_path / "out"
    autoedit.claim_folder(out)  # an earlier run made it
    _clip(out / "out_r0.mp4")
    assert autoedit.main([str(_clip(tmp_path / "clip.mp4")), str(out), "--broll", "--size", "180x320", "--format", "story"]) == 1
    printed = json.loads(capsys.readouterr().out)
    assert list(printed)[:2] == ["status", "plan_errors"] and printed["plan_errors"] == reasons
    assert printed["output"] is None and not (out / "out_r0.mp4").exists(), "an older video must not pass for the result"
    assert Path(printed["receipt"]).is_file()


# Stills first, then approval


def _approve(out: Path) -> None:
    p = out / "stills_approval.json"
    p.write_text(json.dumps(json.loads(p.read_text(encoding="utf-8")) | {"status": "approved"}), encoding="utf-8")


def test_the_full_run_after_stills_explains_the_approval(tmp_path: Path, no_browser, monkeypatch) -> None:
    built: list = []

    def build(work, plan_path, out_path, **_k):
        built.append(Path(plan_path).name)
        shutil.copy2(work / "base.mp4", out_path)
        return {"status": "FAIL", "gates": {"inside_safe": "FAIL"}, "warnings": []}

    monkeypatch.setattr(autoedit, "build", build)
    monkeypatch.setattr(autoplan, "repair", lambda plan, rec: {**plan, "repaired": True})
    clip, out = _clip(tmp_path / "clip.mp4"), tmp_path / "out"
    _run(clip, out)
    approved = (out / "plan_r0.json").read_bytes()
    with pytest.raises(UserError, match=r'approval\.html.*"status": "approved".*stills_approval\.json'):
        _run(clip, out, stills_only=False, rounds=3)

    _approve(out)
    with pytest.raises(UserError, match=r"approved.*--stills-only"):
        _run(clip, out, stills_only=False, rounds=3, music_src="synth")
    assert (out / "plan_r0.json").read_bytes() == approved, "the approved plan stays as it was"
    assert built == []

    rec = _run(clip, out, stills_only=False, rounds=3)
    assert built == ["plan_r0.json"], "a plan changed after the approval would need a new approval"
    assert rec["status"] == "FAIL" and [w for w in rec["warnings"] if "--stills-only" in w]


def test_the_command_on_the_approval_page_works_with_spaces(tmp_path: Path, no_browser) -> None:
    out = tmp_path / "my clips" / "out"
    _run(_clip(tmp_path / "a b.mp4"), out, allow_silent=True)
    page = (out / "approval.html").read_text(encoding="utf-8")
    command = shlex.split(html.unescape(re.search(r"<pre>(.*?)</pre>", page, re.DOTALL).group(1)))
    assert command == ["eyecanndy", "build", str(out / "work"), str(out / "plan_r0.json"), str(out / "out_final.mp4"), "--allow-silent"]


def _kinds_shown(plan: dict, times: list[float]) -> set[str]:
    """Kinds of graphics that have fully arrived and not begun to leave at one of the given moments."""
    return {
        re.sub(r"\d+", "", e["id"])
        for e in plan["elements"]
        for t in times
        if e["t_in"] + e.get("dur_in", 0.16) <= t <= e["t_out"] - e.get("dur_out", 0.28) + 1e-6
    }


@pytest.mark.parametrize("seconds", [2.7, 4.7, 9.0])
def test_the_approval_pictures_show_every_kind_of_graphic(seconds: float) -> None:
    direction = {"headline": "Sea Villa", "price": "$420,000", "area": "145 m²", "cta": "Book a visit", "phone": "+90 555 000 0000", "callouts": [{"t": 0.4, "label": "Exterior"}, {"t": 1.8, "label": "Kitchen"}]}
    person = autoedit._default_person(1080, 1920)
    plan = autoplan.make_plan([], round(seconds * 30), 30.0, (1080, 1920), person, {"format": "realtor_3d"}, direction=direction)
    times = autoedit.still_times(plan)
    kinds = {re.sub(r"\d+", "", e["id"]) for e in plan["elements"]}
    assert any(k.startswith("cta") for k in kinds)
    assert _kinds_shown(plan, times) == kinds
    assert times == sorted(set(times)) and len(times) <= 8
    assert all(abs(t * 30 - round(t * 30)) < 0.01 and 0 <= t < seconds for t in times), "each picture is a frame of the video"


def test_the_approval_pictures_show_every_fact_and_no_moment_twice() -> None:
    direction = {"headline": "House at the lake", "price": "$420,000", "area": "145 m²", "rooms": "3+1", "location": "Lake Road", "cta": "Book a viewing", "callouts": [{"t": 0.0, "label": "Exterior"}, {"t": 5.7, "label": "Lake View"}]}
    plan = autoplan.make_plan([], 351, 30.0, (1080, 1920), autoedit._default_person(1080, 1920), {"format": "realtor_3d"}, direction=direction)
    times = autoedit.still_times(plan)
    deck = next(e for e in plan["elements"] if e["type"] == "orbit_cards")
    stops = [c["t"] for c in deck["cards"]]
    assert all(any(a <= t <= b - 0.3 for t in times) for a, b in zip(stops, [*stops[1:], deck["t_out"]], strict=True)), (stops, times)
    assert all(b - a >= 0.5 for a, b in itertools.pairwise(times)), times


def test_the_approval_pictures_show_the_headline_of_a_tour() -> None:
    """The headline of a six-room tour left before the first picture, so nobody could check it."""
    direction = {"headline": "Sea Villa", "price": "$420,000", "area": "145 m²", "rooms": "3+1", "location": "Lake Road", "floor": "3rd Floor", "features": ["Lift", "Sea View", "Fibre"], "cta": "Book a visit", "agent": "Ada Stone", "phone": "+90 555 000 0000"}
    plan = autoplan.make_plan([], 366, 30.0, (1080, 1920), autoedit._default_person(1080, 1920), {"format": "realtor_3d"}, direction=direction)
    titles = [e for e in plan["elements"] if e["type"] == "text3d"]
    assert titles
    times = autoedit.still_times(plan)
    for e in titles:
        assert any(e["t_in"] + 0.5 * (e["t_out"] - e["t_in"]) <= t <= e["t_out"] for t in times), (e["id"], e["t_in"], e["t_out"], times)


def test_contact_sheet_holds_many_pictures(tmp_path: Path) -> None:
    files = []
    for k in range(6):
        files.append(tmp_path / f"{k}.png")
        Image.new("RGB", (180, 320), (40 * k, 20, 20)).save(files[-1])
    sheet = Image.open(autoedit.build_contact_sheet(files, tmp_path / "sheet.png"))
    assert sheet.width <= 1600 and sheet.height > 2 * 640
    assert sheet.getpixel((16 + 180, 16 + 640 + 16 + 320))[0] > 140, "the fifth picture starts the second row"


# Ideas list


def test_ideas_command_names_mistakes(tmp_path: Path, capsys) -> None:
    ledger, words = tmp_path / "ideas.json", tmp_path / "words.json"
    words.write_text(json.dumps([{"w": w, "t0": k * 0.3, "t1": k * 0.3 + 0.2} for k, w in enumerate(["Prices", "went", "from", "10", "to", "20", "dollars."])]), encoding="utf-8")
    bad = tmp_path / "bad.json"
    bad.write_text('{"text": "no list"}', encoding="utf-8")
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    for argv, says in (
        (["approve", "nope", "--ledger", str(ledger)], "nope"),
        (["scan", str(tmp_path / "none.json"), "--ledger", str(ledger)], "none.json"),
        (["scan", str(bad), "--ledger", str(ledger)], "bad.json"),
        (["scan", str(broken), "--ledger", str(ledger)], "broken.json"),
        (["pulse", "--ledger", str(broken)], "broken.json"),
    ):
        assert opportunities.main(argv) == 2, argv
        err = capsys.readouterr().err
        assert err.count("\n") == 1 and says in err, (argv, err)
    assert opportunities.main(["scan", str(words), "--ledger", str(ledger)]) == 0
    shown = capsys.readouterr()
    assert json.loads(shown.out)[0]["idea"] == "change"
    assert str(ledger) in shown.err, "spoken sentences were stored, so the place is named"
    assert opportunities.main(["approve", "change", "--ledger", str(ledger)]) == 0


def test_a_folder_with_files_of_the_user_is_refused_and_nothing_is_touched(tmp_path: Path, no_browser) -> None:
    clip = _clip(tmp_path / "clip.mp4")
    mine = tmp_path / "project"
    (mine / "stills").mkdir(parents=True)
    for name in ("captions.srt", "cut.mp4", "stills/still_beach.png"):
        (mine / name).write_text("mine", encoding="utf-8")
    (mine / "notes.txt").write_text("mine", encoding="utf-8")
    before = {p: p.read_bytes() for p in mine.rglob("*") if p.is_file()}
    with pytest.raises(UserError, match="already holds captions.srt and 2 more, and no earlier run made it"):
        _run(clip, mine)
    assert {p: p.read_bytes() for p in mine.rglob("*") if p.is_file()} == before

    # other files are no reason to refuse, and the folder of an earlier run is used again
    free = tmp_path / "free"
    free.mkdir()
    (free / "notes.txt").write_text("mine", encoding="utf-8")
    assert _run(clip, free)["status"] == _run(clip, free)["status"] == "STILLS_READY"
    assert (free / "notes.txt").read_text(encoding="utf-8") == "mine"

    # a brief of the same name that is not the one passed
    brief, other = tmp_path / "brief.txt", tmp_path / "third"
    other.mkdir()
    brief.write_text("Headline: Hello", encoding="utf-8")
    (other / "brief.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(UserError, match="already holds brief.txt"):
        autoedit.claim_folder(other, clip, brief=brief)


def test_corrected_words_are_never_replaced_by_recognised_ones(tmp_path: Path) -> None:
    autoedit.claim_folder(tmp_path)
    heard = tmp_path / "raw_words.json"
    autoedit._write_heard(tmp_path, [{"w": "Ana", "t0": 0, "t1": 1}])
    autoedit._keep_corrections(tmp_path)  # nothing was changed
    heard.write_text(heard.read_text(encoding="utf-8").replace("Ana", "Hannah"), encoding="utf-8")
    with pytest.raises(UserError, match="holds corrected words.*--words"):
        autoedit._keep_corrections(tmp_path)
    autoedit._write_heard(tmp_path, json.loads(heard.read_text(encoding="utf-8")), by_hand=True)
    with pytest.raises(UserError, match="holds corrected words"):
        autoedit._keep_corrections(tmp_path)
