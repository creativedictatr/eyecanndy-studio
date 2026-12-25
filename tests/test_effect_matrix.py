"""All 83 ready effects on the clips people have: both orientations, three frame rates, with and without sound."""

from __future__ import annotations

import os
import shlex
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from eyecanndy import atlas_bridge, effects, media

FX = {t["id"]: t for t in atlas_bridge.load_atlas() if t.get("ffmpeg")}
TWO_CLIPS = [i for i, t in FX.items() if effects.effect_input_mode(t) == "dual"]
SPHERE = {"omnidirectional", "tiny-planet"}
NEEDS_TEXT = {"title-card", "label-callout-box", "one-word-captions"}

# What an editor is promised. An effect that is not listed keeps the length, the size and the sound of the clip.
SECONDS: dict[str, Callable[[float], float]] = {
    "slow-motion": lambda d: 4 * d,
    "fast-motion": lambda d: d / 4,
    "hyperlapse": lambda d: d / 10,
    "timelapse": lambda d: d / 10,
    "step-print": lambda d: 2 * d,
    "boomerang": lambda d: 2 * d,
    "freeze-frame": lambda d: d + 2,
    "speed-ramp": lambda d: d + 3 * min(1, d / 3),
    "jump-cut": lambda d: d / 2,
    "infinite-loop": lambda d: 3 * (d - 0.5),
    "whip-transition": lambda d: 2 * d - 0.3,
    "wipe": lambda d: 2 * d - 0.5,
    "cross-dissolve": lambda d: 2 * d - 0.5,
    "smash-cut": lambda d: 2 * d,
    "title-card": lambda d: 3,
}
SOUND = {
    **dict.fromkeys(
        ("slow-motion", "fast-motion", "step-print", "jump-cut", "speed-ramp", "reverse-motion", "boomerang", "infinite-loop"), "retimed"
    ),
    **dict.fromkeys(("whip-transition", "wipe", "cross-dissolve", "smash-cut"), "mixed"),
    **dict.fromkeys(("hyperlapse", "timelapse"), "dropped"),
    "title-card": "none",
}
CASES = {
    "landscape 24 with sound": ((320, 180), "24", True),
    "portrait 30 silent": ((180, 320), "30", False),
    "portrait 23.976 with sound": ((180, 320), "24000/1001", True),
}


def _clip(path: Path, size: tuple[int, int], rate: str, sound: bool, *, seconds: float = 2, picture: str = "testsrc2=s={s}") -> Path:
    src = f"{picture.format(s=f'{size[0]}x{size[1]}')}:r={rate}:d={seconds + 0.02}"
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src]
    cmd += ["-f", "lavfi", "-i", f"sine=f=330:r=48000:d={seconds + 0.5}", "-c:a", "aac"] if sound else []
    frames = round(seconds * Fraction(rate))
    cmd += ["-frames:v", str(frames), "-t", str(float(frames / Fraction(rate))), "-c:v", "libx264", "-preset", "ultrafast"]
    subprocess.run([*cmd, "-pix_fmt", "yuv420p", str(path)], check=True, stdin=subprocess.DEVNULL)
    return path


def _footage(folder: Path, size: tuple[int, int], rate: str, sound: bool, seconds: float = 2) -> dict[str, Path]:
    w, h = size
    green = f"color=c=0x00B140:s={{s}},drawbox=x={w // 3}:y={h // 4}:w={w // 3}:h={h}:c=0xC08060:t=fill,fps={rate},trim=end={seconds + 1}"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", green.format(s=f"{w}x{h}"), "-t", str(seconds), str(folder / "g.mp4")],
        check=True,
        stdin=subprocess.DEVNULL,
    )
    sound_in = ["-f", "lavfi", "-i", f"sine=f=330:r=48000:d={seconds}", "-c:a", "aac"] if sound else []
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(folder / "g.mp4"), *sound_in, "-c:v", "copy", "-t", str(seconds), str(folder / "green.mp4")],
        check=True,
        stdin=subprocess.DEVNULL,
    )
    return {
        "a": _clip(folder / "a.mp4", size, rate, sound, seconds=seconds),
        "b": _clip(folder / "b.mp4", size, rate, sound, seconds=seconds, picture="testsrc=s={s}"),
        "green": folder / "green.mp4",
        "sphere": _clip(folder / "sphere.mp4", (320, 160), rate, sound, seconds=seconds),
    }


def _first(fx: str, clips: dict[str, Path]) -> Path | None:
    if fx == "title-card":
        return None
    return clips["green" if fx == "chroma-key" else "sphere" if fx in SPHERE else "a"]


def _second(fx: str, clips: dict[str, Path]) -> Path | None:
    return None if fx not in TWO_CLIPS else clips["green" if fx == "creator-cutout-over-broll" else "b"]


def _size(fx: str, clip: Path | None) -> tuple[int, int]:
    if fx in {"title-card", "rule-of-thirds", "lead-room"}:
        return 1080, 1920
    info = media.probe(clip)
    return (info.height, info.height) if fx == "tiny-planet" else (info.width, info.height)


def _decode(path: Path) -> tuple[np.ndarray, float]:
    """Decode the whole file: every picture as 64x64 grey, and the seconds of sound."""
    raw_v, raw_a = path.with_suffix(".v"), path.with_suffix(".a")
    cmd = ["ffmpeg", "-v", "error", "-xerror", "-y", "-i", str(path)]
    cmd += ["-map", "0:v", "-vf", "scale=64:64:flags=area,format=gray", "-fps_mode", "passthrough", "-f", "rawvideo", str(raw_v)]
    if media.probe(path).has_audio:
        cmd += ["-map", "0:a", "-ac", "1", "-ar", "8000", "-f", "s16le", str(raw_a)]
    r = subprocess.run(cmd, check=False, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert r.returncode == 0 and not r.stderr, f"{path.name} does not play: {r.stderr[:300]}"
    return np.fromfile(raw_v, "uint8").reshape(-1, 64, 64), raw_a.stat().st_size / 16000 if raw_a.exists() else 0.0


def _look(fx: str, out: Path, size: tuple[int, int], rate: str, seconds: float, *, pasted: bool = False) -> list[str]:
    """Every broken promise about the picture of one output, in words.

    A pasted command leaves two things to FFmpeg: the end may be 0.1 s off, and version 8 and
    newer store slowed pictures once, at their own rate, instead of repeating them. Both play as they should.
    """
    info, (pictures, sound) = media.probe(out), _decode(out)
    slack = 0.12 if pasted else 0.06
    long = info.duration_s if pasted else len(pictures) / info.fps
    wrong = []
    if (info.codec, info.pix_fmt) != ("h264", "yuv420p"):
        wrong.append(f"{info.codec} {info.pix_fmt}")
    if (info.width, info.height) != size:
        wrong.append(f"size {info.width}x{info.height}, not {size[0]}x{size[1]}")
    if info.rate_arg != rate and not (pasted and info.rate_arg == {"slow-motion": "15/2", "step-print": "15"}.get(fx)):
        wrong.append(f"rate {info.rate_arg}, not {rate}")
    if abs(long - seconds) > (slack if pasted else 1.6 / info.fps):
        wrong.append(f"{long:.2f} s of picture, not {seconds:.2f}")
    if pictures[len(pictures) // 2].max() < 60:
        wrong.append("black")
    if info.has_audio and abs(sound - long) > slack:
        wrong.append(f"{sound:.2f} s of sound under {long:.2f} s of picture")
    return wrong


def _run_all(jobs: list[tuple[str, Path | None, Path | None]], out_dir: Path, rate: str, seconds: float) -> None:
    out_dir.mkdir()
    lacking = effects.unavailable_here()

    def one(job: tuple[str, Path | None, Path | None]) -> str:
        fx, first, second = job
        out = out_dir / f"{fx}.mp4"
        res = effects.apply_effect(fx, first, out, second=second, text="SALE 50% OFF" if fx in NEEDS_TEXT else None)
        if fx in lacking:  # a plain FFmpeg from Homebrew cannot draw text: that must be said, not tried
            return "" if res["exit_code"] == 2 and lacking[fx][0] in res["error"] else f"{fx}: {res}"
        if res["exit_code"] != 0:
            return f"{fx}: exit {res['exit_code']}: {res.get('error')}"
        size = _size(fx, first)
        fps = "30" if fx == "title-card" else rate
        wrong = _look(fx, out, size, fps, SECONDS.get(fx, lambda d: d)(seconds))
        info = media.probe(out)
        heard = any(c is not None and media.probe(c).has_audio for c in ((first, second) if SOUND.get(fx) == "mixed" else (second,) if "cutout" in fx else (first,)))
        label = SOUND.get(fx, "kept") if heard else "none"
        if res.get("audio") != label:
            wrong.append(f"sound called {res.get('audio')}, not {label}")
        if info.has_audio != (label in {"kept", "retimed", "mixed"}):
            wrong.append(f"sound track present: {info.has_audio}, although the sound is {label}")
        told, real = res.get("output_video"), {"width": info.width, "height": info.height, "fps": info.fps, "duration_s": info.duration_s}
        if told != pytest.approx(real, abs=0.01):
            wrong.append(f"the result says {told}")
        return f"{fx}: {'; '.join(wrong)}" if wrong else ""

    with ThreadPoolExecutor(os.cpu_count() or 2) as pool:
        broken = [line for line in pool.map(one, jobs) if line]
    assert not broken, "\n" + "\n".join(broken)
    left = {p.name for p in out_dir.iterdir() if p.suffix not in {".v", ".a"}}
    assert left == {f"{fx}.mp4" for fx, _, _ in jobs if fx not in lacking}, "a run left something behind"


@pytest.mark.parametrize("case", CASES)
def test_all_83_effects_keep_their_promises(case: str, tmp_path: Path) -> None:
    size, rate, sound = CASES[case]
    clips = _footage(tmp_path, size, rate, sound)
    assert len(FX) == 83
    _run_all([(fx, _first(fx, clips), _second(fx, clips)) for fx in FX], tmp_path / "out", rate, media.probe(clips["a"]).duration_s)


def test_two_clips_that_do_not_match(tmp_path: Path) -> None:
    """A silent portrait clip and a landscape clip with sound: other size, other rate, other clock."""
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
    one = _footage(tmp_path / "one", (180, 320), "30", False)
    two = _footage(tmp_path / "two", (426, 240), "25", True)
    assert len(TWO_CLIPS) == 11
    _run_all([(fx, _first(fx, one), _second(fx, two)) for fx in TWO_CLIPS], tmp_path / "out", "30", 2)


def test_every_recipe_works_as_pasted(tmp_path: Path) -> None:
    """The commands in the atlas are there to be pasted into a terminal, next to any clip."""
    clips = _footage(tmp_path, (180, 320), "30", True, seconds=3)
    fixed = {"whip-transition": 5.0, "wipe": 5.0, "cross-dissolve": 5.0, "jump-cut": 2.0}  # 2 s is written in the command

    def one(fx: str) -> str:
        folder = tmp_path / fx
        folder.mkdir()
        first, second = _first(fx, clips), _second(fx, clips)
        for name, clip in (("in.mp4", first), ("b.mp4", second)):
            if clip:
                os.link(clip, folder / name)
        r = subprocess.run(shlex.split(FX[fx]["ffmpeg"]), check=False, cwd=folder, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if r.returncode:
            return f"{fx}: {r.stderr[-200:]}"
        seconds = fixed.get(fx) or SECONDS.get(fx, lambda d: d)(3)
        wrong = [w for w in _look(fx, folder / "out.mp4", _size(fx, first), "30", seconds, pasted=True) if fx not in fixed or "of sound" not in w]
        return f"{fx}: {'; '.join(wrong)}" if wrong else ""

    lacking = {"drawtext"} - media.filters()
    todo = [fx for fx, t in FX.items() if not any(f"{name}=" in t["ffmpeg"] for name in lacking)]
    with ThreadPoolExecutor(os.cpu_count() or 2) as pool:
        broken = [line for line in pool.map(one, todo) if line]
    assert not broken, "\n" + "\n".join(broken)
