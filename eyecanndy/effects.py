"""Run the 83 FFmpeg recipes of the technique atlas on real footage.

A recipe in the atlas is a command to paste into a terminal. This module adds what a paste
cannot know: it reads the clips first, converts HDR, makes a second clip match the first,
stretches moves and cuts to the length of the clip, takes the sound along, and moves the
result into place only when it is complete.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import itertools
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unicodedata
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np
from PIL import ImageFont

from eyecanndy import atlas_bridge, core, media, qc
from eyecanndy.errors import UserError

DEFAULT_TIMEOUT_S = 180
CONTAINERS = (".mp4", ".mov", ".m4v", ".mkv")
FONT = Path(__file__).with_name("fonts") / "Poppins-ExtraBold.ttf"

TRANSITIONS = ("whip-transition", "wipe", "cross-dissolve")
SPHERE = ("omnidirectional", "tiny-planet")
TEXT = ("title-card", "label-callout-box", "one-word-captions")
# Which clip holds the person in front of the screen.
KEYED = {"chroma-key": "INPUT", "creator-cutout-over-broll": "--second"}
INSETS = ("screen-in-screen", "creator-cutout-over-broll")  # the second clip keeps its own shape
# These hold the whole clip in memory before the first picture is written.
BACKWARDS = ("reverse-motion", "boomerang", "infinite-loop")
RETIMED = ("slow-motion", "fast-motion", "step-print", "jump-cut", "speed-ramp", *BACKWARDS)
SILENT = ("hyperlapse", "timelapse")
TO_709 = f"scale=out_color_matrix=bt709:out_range=tv:{core.EXACT_COLOURS}"

# What an editor should know before trusting the name of an effect.
NOTES = {
    "pan": "Moves a window over the picture, enlarged 1.4 times. It shows less of the scene, not more like a turning camera.",
    "tilt": "Moves a window over the picture, enlarged 1.4 times. It shows less of the scene, not more like a turning camera.",
    "split-diopter": "Blurs a soft upright band at two thirds of the width, like the edge of such a lens. Near and far must already be sharp.",
    "tilt-shift": "Blurs the top and the bottom of the picture. It works best on a scene filmed from above.",
    "magnification": "Enlarges a round area in the middle of the picture and does not follow a subject.",
    "masking": "Shows the second clip through a round window in the middle of the first and does not follow a subject.",
    "duplication": "Shows the middle of the picture twice, the right copy 0.6 s later. It does not cut out a person.",
    "slit-scan": "Builds the picture from 30 strips, each 1/30 s later than the one above. It shows only where something moves.",
    "thermal": "Colours the picture by brightness. It does not measure heat.",
    "x-ray": "Shows a moving negative of the picture. It does not see through anything.",
    "spotlight": "Darkens everything outside a soft circle in the upper middle. It cannot light the scene again.",
    "silhouette": "Pushes dark areas to black. It needs a subject in front of a much brighter background.",
    "stop-motion": "Holds each picture for 1/8 s with small jumps. Real stop motion is photographed one picture at a time.",
    "wigglegram": "Rocks the first 0.5 s back and forth. The clip must hold the views: a quick slide sideways past a still subject.",
    "echo-print": "Leaves trails behind bright things. It needs a bright subject in front of a dark background.",
    "light-painting": "Leaves trails behind bright things. It needs a moving light in a dark scene.",
    "day-for-night": "Darkens the picture and turns it blue. A bright sky and hard shadows still look like day.",
    "low-key-lighting": "Darkens the picture and its corners. It cannot move the light.",
    "high-key-lighting": "Brightens the picture and softens the contrast. It cannot move the light.",
    "dodging-and-burning": "Darkens the corners and lifts the middle. It does not know where the face is.",
    "180-degree-rule": "Mirrors the picture, so writing in it reads backwards.",
    "rule-of-thirds": "Crops a fixed 1080x1920 window and does not look for the subject.",
    "lead-room": "Crops a fixed 1080x1920 window for a subject in the middle who looks to the right.",
    "one-word-captions": "Shows the words of --text one after the other, 0.4 s each. They do not follow speech: eyecanndy autoedit does that.",
}


class EffectError(UserError, ValueError):
    """A wrong argument, or a clip this effect cannot use."""


def _scrub_home(text: str) -> str:
    homes = sorted({str(Path.home().resolve()), str(Path.home())}, key=len, reverse=True)
    out = text
    for h in homes:
        if h:
            out = out.replace(h, "~")
    return out


def effect_input_mode(tech: dict[str, Any]) -> str | None:
    """Classify an atlas technique's FFmpeg route as single, dual, generator, or None."""
    cmd = tech.get("ffmpeg")
    if not cmd or not isinstance(cmd, str):
        return None
    if "-i b.mp4" in cmd:
        return "dual"
    if "-f lavfi" in cmd and "color=" in cmd and "-i in.mp4" not in cmd:
        return "generator"
    return "single"


def inspect_technique(tech_id_or_alias: str, path: Path | None = None) -> dict[str, Any] | None:
    """Find an atlas technique by exact id, folded id, or exact name/alias."""
    key = core.fold_key(tech_id_or_alias.strip())
    if not key:
        return None
    entries = atlas_bridge.load_atlas(path)
    for t in entries:
        if core.fold_key(t.get("id", "")) == key:
            return t
    for t in entries:
        if core.fold_key(t.get("name", "")) == key:
            return t
    for t in entries:
        if any(core.fold_key(a) == key for a in (t.get("aliases") or [])):
            return t
    return None


def _recipe_filters(tech: dict[str, Any]) -> set[str]:
    """Names of the filters a recipe is written with."""
    words = shlex.split(tech["ffmpeg"])
    graphs = [g for option, g in itertools.pairwise(words) if option in ("-vf", "-af", "-filter_complex")]
    bare = [re.sub(r"'[^']*'", "", g) for g in graphs]
    return {name for g in bare for name in re.findall(r"(?:^|[,;\]])\s*([a-z]\w*)(?=[=,;\[]|$)", g)}


def unavailable_here() -> dict[str, list[str]]:
    """Effects this FFmpeg cannot run, each with the filters it lacks."""
    lacking = {t["id"]: media.missing_filters(_recipe_filters(t)) for t in atlas_bridge.load_atlas() if t.get("ffmpeg")}
    return {fx: names for fx, names in lacking.items() if names}


def _needs(fx: str, mode: str | None) -> list[str]:
    said = {
        "a second clip": mode == "dual",
        f"a green or blue screen behind the person in {KEYED.get(fx)}": fx in KEYED,
        "360-degree footage, twice as wide as high": fx in SPHERE,
        "text": fx in TEXT,
    }
    return [need for need, yes in said.items() if yes]


def _sound(fx: str) -> str:
    """What happens to the sound of a clip that has some."""
    if fx == "title-card":
        return "none"
    if fx in SILENT:
        return "dropped"
    if fx in (*TRANSITIONS, "smash-cut"):
        return "mixed"
    return "retimed" if fx in RETIMED else "kept"


def list_effects(
    *,
    family: str | None = None,
    role: str | None = None,
    inputs: str | None = None,
    path: Path | None = None,
) -> list[dict[str, Any]]:
    """List every effect with the clips it needs, what it does to the sound, and its limits."""
    hits = atlas_bridge.search(None, family=family, role=role, has_ffmpeg=True, limit=1000, path=path)
    wanted = core.fold_key(inputs) if inputs else None
    out: list[dict[str, Any]] = []
    for t in hits:
        mode = effect_input_mode(t)
        if wanted and mode != wanted:
            continue
        out.append(
            {
                "id": t["id"],
                "name": t["name"],
                "family": t["family"],
                "short_form_role": t.get("short_form_role"),
                "inputs": mode,
                "needs": _needs(t["id"], mode),
                "sound": _sound(t["id"]),
                "note": NOTES.get(t["id"]),
                "kinetik_effect": t.get("kinetik_effect"),
                "risk_notes": t.get("risk_notes"),
                "ffmpeg": t.get("ffmpeg"),
            }
        )
    return out


# --- text -------------------------------------------------------------------------------------


@functools.cache
def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT), size, layout_engine=ImageFont.Layout.BASIC)


def _clean_text(text: str) -> str:
    if any(unicodedata.category(ch) == "Cc" for ch in text):
        raise EffectError("--text must be one line without control characters")
    clean = unicodedata.normalize("NFC", text).strip()
    if not clean:
        raise EffectError("--text is empty")
    if len(clean) > 80:
        raise EffectError(f"--text is {len(clean)} characters long, the limit is 80")
    font = _font(100)
    empty_box = bytes(font.getmask("\U0010ffff"))
    unknown = sorted({ch for ch in clean if not ch.isspace() and bytes(font.getmask(ch)) == empty_box})
    if unknown:
        raise EffectError(f"the built-in font cannot draw {' '.join(unknown)}: use Latin letters, digits and usual signs")
    return clean


def _wrap(text: str, size: int, width: float) -> list[str] | None:
    """The text in lines no wider than `width`, or None when one word alone is wider."""
    lines: list[str] = []
    for word in text.split():
        if _font(size).getlength(word) > width:
            return None
        longer = f"{lines[-1]} {word}" if lines else word
        if lines and _font(size).getlength(longer) <= width:
            lines[-1] = longer
        else:
            lines.append(word)
    return lines


def _fit(text: str, size: int, width: float, most_lines: int) -> tuple[int, list[str]]:
    """The largest size, at most `size`, at which the text fits."""
    while size > 6:
        lines = _wrap(text, size, width)
        if lines and len(lines) <= most_lines:
            return size, lines
        size -= 1
    raise EffectError("--text does not fit into this small picture: use fewer characters")


def _escape(text: str) -> str:
    """Text as FFmpeg reads it back unchanged: once for the option, once for the filter graph."""
    option = re.sub(r"([\\':])", r"\\\1", text)
    return re.sub(r"([\\'\[\],;])", r"\\\1", option)


def _draw(line: str, size: int, baseline: float, extra: str = "") -> str:
    return (
        f"drawtext=fontfile={_escape(str(FONT))}:text={_escape(line)}:expansion=none:fontsize={size}"
        f":fontcolor=white:x=(w-tw)/2:y={baseline:.0f}-max_glyph_a{extra}"
    )


def _text_filters(fx: str, text: str, w: int, h: int, seconds: float) -> str:
    """Draw the text large, but always inside the picture, whatever its length."""
    short = min(w, h)
    if fx == "one-word-captions":
        words = text.split()
        step = min(0.4, seconds / len(words))
        if step < 0.15:
            raise EffectError(f"{len(words)} words are too many for a clip of {seconds:.1f} s: use fewer words or a longer clip")
        out = []
        for k, word in enumerate(words):
            size, _ = _fit(word, round(short / 14), w * 0.9, 1)
            when = f":borderw={max(1, round(short / 180))}:enable='gte(t,{k * step:.3f})*lt(t,{(k + 1) * step:.3f})'"
            out.append(_draw(word, size, h * 0.7 + size, when))
        return ",".join(out)
    title = fx == "title-card"
    size, lines = _fit(text, round(short / (11 if title else 18)), w * 0.84, 4 if title else 3)
    rise, drop = _font(size).getmetrics()
    step = round(size * 1.25)
    high = rise + drop + step * (len(lines) - 1)
    top = (h - high) / 2 if title else h * 0.18
    draw = [_draw(line, size, top + rise + k * step) for k, line in enumerate(lines)]
    if not title:
        wide, pad = max(_font(size).getlength(line) for line in lines), round(size * 0.3)
        box = f"drawbox=x={(w - wide) / 2 - pad:.0f}:y={top - pad / 2:.0f}:w={wide + 2 * pad:.0f}:h={high + pad:.0f}:c=0x2E3BFF:t=fill"
        draw.insert(0, box)
    return ",".join(draw)


# --- green screen -----------------------------------------------------------------------------


def _yuv(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    """An 8-bit colour as BT.709 video stores it."""
    r, g, b = rgb
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return round(16 + y * 219 / 255), round(128 + (b - y) / 1.8556 * 224 / 255), round(128 + (r - y) / 1.5748 * 224 / 255)


def _screen_colour(info: media.VideoInfo) -> tuple[int, int, int] | None:
    """The colour of the screen, read from the upper edge of one picture, or None when that edge is no green or blue."""
    w, h = 96, 96
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / "picture.yuv"
        look = [*_colours(info), f"scale={w}:{h}:flags=area", "format=yuv444p"]
        cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{(info.duration_s or 0) / 2:.3f}", "-i", media.arg(info.path)]
        media.run_ok([*cmd, "-map", "0:V:0", "-frames:v", "1", "-vf", ",".join(look), "-f", "rawvideo", raw], f"reading {info.path.name}", timeout=60)
        planes = np.fromfile(raw, "uint8").reshape(3, h, w)
    edge = np.zeros((h, w), bool)
    edge[:8] = edge[:56, :8] = edge[:56, -8:] = True
    y, u, v = (plane[edge].astype(int) for plane in planes)
    for screen in ((u <= 116) & (v <= 110), (u >= 160) & (v <= 128)):
        if screen.mean() >= 0.5:
            return tuple(int(np.median(plane[screen])) for plane in (y, u, v))
    return None


def _key(fx: str, graph: str, first: media.VideoInfo, second: media.VideoInfo, key_color: str | None) -> str:
    """Put the colour of the real screen into the recipe."""
    person, other = (first, second) if KEYED[fx] == "INPUT" else (second, first)
    if key_color is not None:
        m = re.fullmatch(r"(?:#|0x)?([0-9a-fA-F]{6})", key_color.strip())
        if not m:
            raise EffectError(f"--key-color must be a colour such as 00B140, not {key_color!r}")
        colour = _yuv(tuple(bytes.fromhex(m[1])))
    else:
        found = _screen_colour(person)
        if found is None:
            advice = (
                f"The screen is in {other.path.name}: swap the two clips"
                if _screen_colour(other)
                else "If there is one, name its colour, for example --key-color 00B140"
            )
            raise EffectError(f"no green or blue screen at the edge of {person.path.name}, the clip given as {KEYED[fx]}. {advice}")
        colour = found
    y, u, v = colour
    spill = "blue" if u > 128 else "green"
    # A dull screen is closer to skin and grey cloth, so fewer colours around it may count as screen.
    reach = min(0.19, 0.85 * math.hypot(u - 128, v - 128) / (255 * math.sqrt(2)))
    graph = re.sub(r"chromakey=[^,]*", f"chromakey=0x{y:02X}{u:02X}{v:02X}:{reach * 0.74:.3f}:{reach * 0.26:.3f}:yuv=1", graph)
    # despill works in RGB. Say how to come back, or the person changes colour.
    return graph.replace("despill=green", f"despill={spill},{TO_709},format=yuva420p")


# --- one graph from recipe, clips and options -------------------------------------------------


def _colours(info: media.VideoInfo) -> list[str]:
    """Bring any clip to BT.709, the colours every recipe and player here expects."""
    sdr = media.sdr_filter(info)
    first = sdr or f"scale=in_color_matrix={info.matrix}:out_color_matrix=bt709:out_range=tv:{core.EXACT_COLOURS},format=yuv420p"
    return [first, media.BT709]


def _prepared(info: media.VideoInfo, size: tuple[int, int], rate: Fraction, frames: int, *, inset: bool = False) -> str:
    """One clip with the wanted size, rate and number of pictures."""
    (w, h), (iw, ih) = size, (info.width, info.height)
    if inset:
        k = min(Fraction(w, iw), Fraction(h, ih))
        w, h = max(2, int(iw * k / 2) * 2), max(2, int(ih * k / 2) * 2)
        tw, th = w, h
    elif (iw - iw % 2, ih - ih % 2) == (w, h):
        tw, th = iw, ih
    else:
        k = max(Fraction(w, iw), Fraction(h, ih))
        tw, th = math.ceil(iw * k), math.ceil(ih * k)
    chain = [*_colours(info), f"scale={tw}:{th}:{core.EXACT_COLOURS}", "setsar=1"]
    if (tw, th) != (w, h):
        chain.append(f"crop={w}:{h}")
    chain.append("format=yuv420p")  # otherwise the next filter may ask for another format and change the colours
    # A clip whose picture starts late or ends early is filled with its first or last picture.
    chain += [f"fps={rate}:start_time=0", f"tpad=stop_mode=clone:stop_duration={float(frames / rate) + 1:.3f}", f"trim=end_frame={frames}"]
    return ",".join(chain)


def _finish(rate: Fraction, frames: int) -> str:
    return (
        f"fps={rate},tpad=stop_mode=clone:stop_duration=1,trim=end_frame={frames},"
        f"{TO_709},format=yuv420p,setsar=1,{media.BT709}"
    )


def _heard(k: int, info: media.VideoInfo, seconds: float, *, stereo: bool = False) -> str:
    """The sound of clip `k`, exactly as long as its picture; silence for a clip without sound."""
    if not info.has_audio:
        return f"anullsrc=r=48000:cl=stereo,atrim=end={seconds:.6f}"
    shape = ",aformat=sample_fmts=fltp:channel_layouts=stereo" if stereo else ""
    return f"[{k}:a:0]aresample=48000:async=1:first_pts=0{shape},apad,atrim=end={seconds:.6f}"


def _number(value: float) -> str:
    return f"{value:.6f}".rstrip("0").rstrip(".")


def _every_other(piece: float, d: float) -> str:
    """Sound filters that keep the first, third, fifth ... piece. `aselect` would be shorter, but FFmpeg 8.0 ignores it."""
    cuts = [k * piece for k in range(1, math.ceil(d / piece - 1e-6))]
    if not cuts:
        return "anull"
    names = [f"[p{k}]" for k in range(len(cuts) + 1)]
    kept, left = names[::2], names[1::2]
    each = [f"{name}asetpts=PTS-STARTPTS{name[:-1]}k]" for name in kept]
    return ";".join(
        [f"asegment=timestamps={'|'.join(map(_number, cuts))}{''.join(names)}", *(f"{name}anullsink" for name in left), *each]
        + [f"{''.join(f'{name[:-1]}k]' for name in kept)}concat=n={len(kept)}:v=0:a=1"]
    )


def _retime(fx: str, graph: str, sound: str, d: float, fps: float) -> tuple[str, str, float]:
    """Recipe, sound filters and length of the result for a clip of `d` seconds."""
    if fx in ("slow-zoom", "ken-burns"):  # these last as long as the clip
        graph = re.sub(r"min\(t/[\d.]+,1\)", f"min(t/{_number(d)},1)", graph)
    else:  # a move that the clip is too short for would stop half-way
        graph = re.sub(r"min\(t/([\d.]+),1\)", lambda m: f"min(t/{_number(min(float(m[1]), d))},1)", graph)
    if fx == "motion-blur":  # FFmpeg 6 forgets here which colours the picture has
        graph = re.sub(r"tmix=[^,;\[]*", lambda m: f"{m[0]},{media.BT709}", graph)
    if fx == "axial-cut":
        graph = graph.replace("gte(t,1.5)", f"gte(t,{_number(d / 2)})")
    if fx == "slow-motion":
        return graph, sound, 4 * d
    if fx == "fast-motion":
        return graph, sound, d / 4
    if fx in SILENT:
        return graph, sound, d / 10
    if fx == "step-print":
        return graph, sound, 2 * d
    if fx == "freeze-frame":
        return graph, sound, d + 2
    if fx == "boomerang":
        return graph, "asplit[s1][s2];[s2]areverse[s3];[s1][s3]concat=n=2:v=0:a=1", 2 * d
    if fx == "jump-cut":
        period = min(2.0, d / 2)
        half = _number(period / 2)
        graph = graph.replace("mod(t,2),1)", f"mod(t,{_number(period)}),{half})").replace("floor(T/2)", f"floor(T/{_number(period)})*{half}")
        whole, rest = divmod(d, period)
        return graph, _every_other(period / 2, d), whole * period / 2 + min(rest, period / 2)
    if fx == "speed-ramp":
        k, k2 = _number(min(1, d / 3)), _number(2 * min(1, d / 3))
        graph = graph.replace("lt(T,1)", f"lt(T,{k})").replace("lt(T,2)", f"lt(T,{k2})").replace("3/TB", f"3*{k}/TB")
        sound = (
            f"asplit=3[s1][s2][s3];[s1]atrim=end={k}[s4];[s2]atrim={k}:{k2},asetpts=PTS-STARTPTS,atempo=0.5,atempo=0.5[s5];"
            f"[s3]atrim=start={k2},asetpts=PTS-STARTPTS[s6];[s4][s5][s6]concat=n=3:v=0:a=1"
        )
        return graph, sound, d + 3 * min(1, d / 3)
    if fx == "infinite-loop":
        x = max(1, round(min(0.5, d / 3) * fps)) / fps
        graph = re.sub(r"\b(start|end|d)=0\.5\b", lambda m: f"{m[1]}={_number(x)}", graph)
        sound = (
            # Not acrossfade: FFmpeg 6 gives no sound at all when the second part is as long as the fade.
            f"asplit[s1][s2];[s1]atrim=start={x:.6f},asetpts=PTS-STARTPTS,afade=t=out:st={d - 2 * x:.6f}:d={x:.6f}[s3];"
            f"[s2]atrim=end={x:.6f},afade=t=in:d={x:.6f},adelay={1000 * (d - 2 * x):.3f}:all=1[s4];"
            f"[s3][s4]amix=2:normalize=0:duration=first,asplit=3[s5][s6][s7];[s5][s6][s7]concat=n=3:v=0:a=1"
        )
        return graph, sound, 3 * (d - x)
    return graph, sound, d


def _join(fx: str, graph: str, d: float, d2: float, offset: float | None, meta: dict[str, Any]) -> tuple[str, str, float]:
    """The same for effects that play one clip after the other. By default nothing of the first clip is lost."""
    if fx == "smash-cut":
        return graph, "[s1][s2]concat=n=2:v=0:a=1", d + d2
    long = float(re.search(r"duration=([\d.]+)", graph)[1])
    long = min(long, d / 2, d2 / 2)
    latest = d - long
    at = latest if offset is None else min(offset, latest)
    if offset is not None and offset > latest + 0.001:
        meta["warnings"].append(f"--offset {offset:g} is too late for a first clip of {d:.2f} s. The change starts at {at:.2f} s.")
    elif latest - at > 0.05:
        meta["warnings"].append(f"The last {latest - at:.2f} s of the first clip are not shown, because --offset starts the change at {at:.2f} s.")
    meta["adjusted_offset_s"], meta["transition_s"] = round(at, 3), round(long, 3)
    graph = re.sub(r"duration=[\d.]+:offset=[\d.]+", f"duration={_number(long)}:offset={_number(at)}", graph)
    graph = re.sub(r"between\(t,[\d.]+,[\d.]+\)", f"between(t,{_number(max(0, at - 0.05))},{_number(at + long + 0.05)})", graph)
    return graph, f"[s1]atrim=end={at + long:.6f}[s3];[s3][s2]acrossfade=d={long:.6f}", at + d2


def _local(raw: str | os.PathLike, label: str) -> Path:
    text = os.fspath(raw).strip()
    if not text:
        raise EffectError(f"{label} is empty")
    if media.is_url(text):
        raise EffectError(f"{label} must be a file on this computer, not a web address: {text}")
    return Path(text)


def _same_file(a: Path, b: Path) -> bool:
    return a.resolve() == b.resolve() or (a.exists() and b.exists() and os.path.samefile(a, b))


def _seconds(value: object, name: str, least: float, most: float = math.inf) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not least <= value <= most:
        span = f"from {least:g} to {most:g}" if most < math.inf else f"{least:g} or more"
        raise EffectError(f"{name} must be a number of seconds, {span}, not {value!r}")


def _told(info: media.VideoInfo) -> dict[str, Any]:
    return {
        "width": info.width,
        "height": info.height,
        "fps": round(info.fps, 3),
        "duration_s": None if info.duration_s is None else round(info.duration_s, 3),
    }


def _read(path: Path, meta: dict[str, Any]) -> media.VideoInfo:
    info = media.probe(path)
    if not info.duration_s or info.duration_s * info.fps < 2:
        raise EffectError(f"{path.name} is a still picture or has no known length: an effect needs a video")
    if info.hdr:
        meta["warnings"].append(f"{path.name} is an HDR clip ({info.hdr}). It was converted to normal colours, because effects write SDR video.")
    return info


def _enough_memory(fx: str, w: int, h: int, frames: int) -> None:
    need = w * h * 1.5 * frames
    try:
        have = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, ValueError, OSError):  # Windows has no sysconf
        have = 8e9
    if need > have * 0.6:
        raise EffectError(
            f"{fx} keeps the whole clip in memory, here about {need / 1e9:.0f} GB, and this computer has {have / 1e9:.0f} GB."
            f" Use at most {100 * have * 0.6 / need:.0f} % of this clip, or make it smaller first"
        )


def build_ffmpeg_argv(
    tech: dict[str, Any],
    inp: str | Path | None,
    out: str | Path,
    *,
    second: str | Path | None = None,
    text: str | None = None,
    duration: float | None = None,
    offset: float | None = None,
    key_color: str | None = None,
) -> tuple[list[str], dict[str, Any]]:
    """The full FFmpeg command for one effect on these clips, and what a result should say about it."""
    if not tech.get("ffmpeg"):
        raise EffectError(f"{tech.get('id')} has no FFmpeg recipe")
    fx, mode = tech["id"], effect_input_mode(tech)
    meta: dict[str, Any] = {"inputs": mode, "warnings": []}

    out_p = _local(out, "OUTPUT")
    first_p = None if inp is None else _local(inp, "INPUT")
    second_p = None if second is None else _local(second, "--second")
    if out_p.suffix.lower() not in CONTAINERS:
        raise EffectError(f"OUTPUT must end in {', '.join(CONTAINERS)}: {out_p.name}")
    if first_p is None and mode != "generator":
        raise EffectError(f"{fx} needs a clip: eyecanndy effect apply {fx} INPUT OUTPUT")
    if second_p is None and mode == "dual":
        raise EffectError(f"{fx} needs two clips: add --second CLIP")
    useless = {
        "--second": second is not None and mode != "dual",
        "--text": text is not None and fx not in TEXT,
        "--duration": duration is not None and fx != "title-card",
        "--offset": offset is not None and fx not in TRANSITIONS,
        "--key-color": key_color is not None and fx not in KEYED,
    }
    if any(useless.values()):
        raise EffectError(f"{fx} does not use {' or '.join(name for name, yes in useless.items() if yes)}")
    for name, path in (("INPUT", first_p), ("--second", second_p)):
        if path is not None and _same_file(path, out_p):
            raise EffectError(f"OUTPUT is the same file as {name}. Choose another name, so your clip stays as it is")
    _seconds(duration, "--duration", 0.5, 30)
    _seconds(offset, "--offset", 0.05)
    if text is not None:
        text = _clean_text(text)

    words = shlex.split(tech["ffmpeg"])
    if words[0] != "ffmpeg" or words[-1] != "out.mp4":
        raise EffectError(f"the atlas entry {fx} holds no command this version can run")
    option = dict(itertools.pairwise(words))
    lacking = media.missing_filters(_recipe_filters(tech))
    if lacking:
        raise EffectError(
            f"{fx} needs the FFmpeg filter {' and '.join(lacking)}, which FFmpeg {media.ffmpeg_version()} on this computer does not have."
            f" Install a full FFmpeg: {media.install_hint('ffmpeg')}"
        )

    a = _read(first_p, meta) if first_p else None
    b = _read(second_p, meta) if second_p else None
    if fx in SPHERE and abs(a.width / a.height - 2) > 0.02:
        raise EffectError(f"{fx} needs 360-degree footage, which is twice as wide as high. {a.path.name} is {a.width}x{a.height}")

    # The first clip sets the size and the rate. A title card without a clip is vertical, 30 fps.
    w, h = (a.width // 2 * 2, a.height // 2 * 2) if a else (1080, 1920)
    rate = a.rate if a else Fraction(30)
    seconds = duration or 3 if mode == "generator" else a.duration_s
    frames = max(1, round(seconds * rate))
    d = float(frames / rate)
    if fx in BACKWARDS:
        _enough_memory(fx, w, h, frames)

    graph, sound = option.get("-filter_complex") or option["-vf"], option.get("-af") or "anull"
    if fx in TEXT:
        if text is None:
            meta["warnings"].append("No --text was given. The command shows the sample text of the recipe.")
        else:
            graph = _text_filters(fx, text, w, h, d)
    if fx in KEYED:
        graph = _key(fx, graph, a, b, key_color)

    parts = []
    if mode == "generator":
        source = ["-f", "lavfi", "-i", f"color=c=black:s={w}x{h}:r={rate}:d={_number(d)}"]
        parts.append("[0:v]null[main]")
    else:
        source = ["-i", media.arg(a.path)]
        parts.append(f"[0:V:0]{_prepared(a, (w, h), rate, frames)}[main]")
    if mode != "dual":
        graph, sound, d_out = _retime(fx, graph, sound, d, float(rate))
        voices = [(0, a, d)] if a and a.has_audio and fx not in SILENT and mode != "generator" else []
        meta["audio"] = _sound(fx) if mode != "generator" and a.has_audio else "none"
    else:
        source += ["-i", media.arg(b.path)]
        after = fx in (*TRANSITIONS, "smash-cut")
        own = max(1, round(b.duration_s * rate))
        d2 = float(own / rate)
        parts.append(f"[1:V:0]{_prepared(b, (w, h), rate, own if after else frames, inset=fx in INSETS)}[other]")
        if after:
            graph, sound, d_out = _join(fx, graph, d, d2, offset, meta)
            voices = [(0, a, d), (1, b, d2)] if a.has_audio or b.has_audio else []
        else:
            d_out = d
            k, clip = (1, b) if fx == "creator-cutout-over-broll" else (0, a)
            voices = [(k, clip, d)] if clip.has_audio else []
            if d - d2 > 0.1:
                meta["warnings"].append(f"{b.path.name} is shorter than {a.path.name}. Its last picture stands still for the last {d - d2:.2f} s.")
            if not voices and (a.has_audio or b.has_audio):
                meta["warnings"].append(f"The result has no sound: {fx} uses the sound of {clip.path.name}, and that clip has none.")
        meta["audio"] = _sound(fx) if voices else "none"
    if fx in NOTES:
        meta["warnings"].append(NOTES[fx])
    if meta["audio"] == "dropped":
        meta["warnings"].append("The result has no sound: at 10 times the speed it would only be noise.")

    frames_out = max(1, round(d_out * rate))
    long = float(frames_out / rate)
    used = graph.replace("[0:v]", "[main]").replace("[1:v]", "[other]")
    parts.append(f"{'' if '[main]' in used else '[main]'}{used},{_finish(rate, frames_out)}[v]")
    if len(voices) == 1:
        k, clip, length = voices[0]
        parts.append(f"{_heard(k, clip, length)},{sound},apad,atrim=end={long:.6f}[a]")
    elif voices:
        parts += [f"{_heard(k, clip, length, stereo=True)}[s{n}]" for n, (k, clip, length) in enumerate(voices, 1)]
        parts.append(f"{sound},apad,atrim=end={long:.6f}[a]")
    argv = ["ffmpeg", "-v", "error", "-y", *source, "-filter_complex", ";".join([f"sws_{core.EXACT_COLOURS}", *parts]), "-map", "[v]"]
    # The coder is named because the new default of FFmpeg 9 never finishes with some mono sounds at this rate.
    argv += ["-map", "[a]", *media.AAC] if voices else ["-an"]
    argv += ["-c:v", "libx264", "-crf", "18", *media.H264_COMPAT, media.arg(out_p)]
    meta["route"] = "approximation" if fx in NOTES else "recipe"
    if a:
        meta["input_video"] = _told(a)
    if b:
        meta["second_video"] = _told(b)
    meta["output_video"] = {"width": None, "height": None, "fps": round(float(rate), 3), "duration_s": round(long, 3)}
    return argv, meta


def _write(argv: list[str], out: Path, timeout_s: float) -> media.VideoInfo:
    """Run the command into a file next to `out` and swap it in when it is complete."""
    out.parent.mkdir(parents=True, exist_ok=True)
    half = out.with_name(f".{out.stem}.{os.getpid()}.partial{out.suffix}")
    try:
        r = media.run([*argv[:-1], media.arg(half)], timeout=timeout_s)
        if r.returncode != 0:
            why = media.first_error(r.stderr) or f"exit code {r.returncode}"
            more = f". Install a full FFmpeg: {media.install_hint('ffmpeg')}" if "Unknown encoder" in why else ""
            raise EffectError(f"FFmpeg could not write {out.name}: {why}{more}")
        info = media.probe(half)
        os.replace(half, out)
        return info
    except subprocess.TimeoutExpired as exc:
        raise EffectError(f"not finished after {timeout_s:g} s, nothing was written. Give it more time with --timeout {math.ceil(timeout_s * 4)}") from exc
    finally:
        with contextlib.suppress(OSError):
            half.unlink(missing_ok=True)


def apply_effect(
    tech_id_or_alias: str,
    inp: str | Path | None,
    out: str | Path,
    *,
    second: str | Path | None = None,
    text: str | None = None,
    duration: float | None = None,
    offset: float | None = None,
    key_color: str | None = None,
    dry_run: bool = False,
    run_qc: bool = False,
    allow_silent: bool = False,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    atlas_path: Path | None = None,
) -> dict[str, Any]:
    """Run one effect, or only show its command, and say what came out. Problems come back in the result, not as exceptions."""
    tech = inspect_technique(tech_id_or_alias, path=atlas_path)
    if tech is None:
        near = atlas_bridge.close_names(tech_id_or_alias)
        hint = f" Close names: {', '.join(near)}." if near else ""
        return {
            "status": "ERROR",
            "effect_status": "ERROR",
            "exit_code": 2,
            "error": f"technique not found in atlas: {tech_id_or_alias!r}.{hint} To look for one: eyecanndy atlas search WORDS",
        }
    if not tech.get("ffmpeg"):
        same = [e["id"] for e in list_effects(path=atlas_path) if set(e["id"].split("-")) & set(tech["id"].split("-"))]
        also = f" Effects with a similar name: {', '.join(same[:4])}." if same else ""
        return {
            "status": "UNSUPPORTED_FFMPEG",
            "effect_status": "ERROR",
            "exit_code": 2,
            "id": tech["id"],
            "name": tech["name"],
            "family": tech["family"],
            "error": f"{tech['id']} cannot be made from a finished clip. how_to_shoot and how_to_edit say how it is done.{also}",
            "how_to_shoot": tech.get("how_to_shoot"),
            "how_to_edit": tech.get("how_to_edit"),
            "web_mechanism": tech.get("web_mechanism"),
            "kinetik_effect": tech.get("kinetik_effect"),
            "risk_notes": tech.get("risk_notes"),
        }

    result: dict[str, Any] = {
        "status": "DRY_RUN" if dry_run else "PASS",
        "effect_status": "DRY_RUN" if dry_run else "PASS",
        "exit_code": 0,
        "id": tech["id"],
        "name": tech["name"],
        "family": tech["family"],
        "short_form_role": tech.get("short_form_role"),
        "risk_notes": tech.get("risk_notes"),
        "output": _scrub_home(os.fspath(out)),
        "inputs": effect_input_mode(tech),
    }
    try:
        _seconds(timeout_s, "--timeout", 0.001)
        if text is None and tech["id"] in TEXT and not dry_run:
            raise EffectError(f"{tech['id']} needs words: add --text \"YOUR TEXT\"")
        argv, meta = build_ffmpeg_argv(tech, inp, out, second=second, text=text, duration=duration, offset=offset, key_color=key_color)
        result |= {"argv": [_scrub_home(word) for word in argv], **meta}
        if dry_run:
            return result
        result["output_video"] = _told(_write(argv, Path(argv[-1]), timeout_s))
    except (UserError, OSError) as exc:
        words = f"cannot write to {exc.filename}: {exc.strerror}" if isinstance(exc, OSError) else str(exc)
        result.pop("output_video", None)
        return result | {"status": "ERROR", "effect_status": "ERROR", "exit_code": 2, "error": _scrub_home(words), "ffmpeg": tech["ffmpeg"]}

    if run_qc:
        report = qc.audit_video(Path(argv[-1]), allow_silent=allow_silent)
        result["qc"] = report
        if report.get("exit_code", 2) != 0:
            result["status"], result["exit_code"] = report.get("status", "FAIL"), int(report["exit_code"])
            failed = [name for name, state in (report.get("gates") or {}).items() if state == "FAIL"]
            result["warnings"].append(
                f"The effect worked and the file was written, but the check did not pass{': ' + ', '.join(failed) if failed else ''}."
                " Effects do not adjust loudness, so a clip that was too quiet before still is."
            )
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eyecanndy effect", description="List and run the 83 effects of the technique atlas.")
    sub = ap.add_subparsers(dest="sub", required=True)

    ls = sub.add_parser("list", help="list the effects with what each one needs")
    ls.add_argument("--family", help="only one family, for example lens/optics; default: all")
    ls.add_argument("--role", help="only effects for this place in a short video: hook, transition, payoff, loop or none; default: all")
    ls.add_argument("--inputs", choices=("single", "dual", "generator"), help="only effects for one clip, for two clips, or without a clip; default: all")

    run = sub.add_parser("apply", help="run one effect on a clip")
    run.add_argument("id", metavar="EFFECT", help="id, name or alias, for example vignette; eyecanndy effect list shows all")
    run.add_argument("paths", nargs="+", metavar="PATH", help="INPUT and OUTPUT; title-card also works with OUTPUT alone. An existing OUTPUT is replaced")
    run.add_argument("--second", metavar="CLIP", help="the second clip, for effects that need two; it is matched to the size and frame rate of INPUT")
    run.add_argument("--text", help="up to 80 characters for title-card, label-callout-box and one-word-captions, which need it")
    run.add_argument("--duration", type=float, metavar="SECONDS", help="length of a title-card, 0.5 to 30; default 3")
    run.add_argument(
        "--offset",
        type=float,
        metavar="SECONDS",
        help="when whip-transition, wipe or cross-dissolve starts, 0.05 or more; default: at the end of INPUT, so all of it is shown",
    )
    run.add_argument("--key-color", metavar="RRGGBB", help="screen colour for chroma-key and creator-cutout-over-broll; default: read from the edge of the picture")
    run.add_argument("--dry-run", action="store_true", help="show the FFmpeg command and write nothing")
    run.add_argument("--qc", action="store_true", help="check the result with eyecanndy qc; exit 1 when the check fails. Effects do not adjust loudness")
    run.add_argument("--allow-silent", action="store_true", help="with --qc, accept a result without sound")
    run.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_S, metavar="SECONDS", help=f"stop after this time; default {DEFAULT_TIMEOUT_S}")

    args_in = list(sys.argv[1:] if argv is None else argv)
    dashed = next((a for a in args_in if re.fullmatch(r"-[^-].*\.\w{2,4}", a) and not re.fullmatch(r"-[\d.]+", a)), None)
    if dashed and "--" not in args_in:
        print(f"eyecanndy effect: a file name that starts with a dash looks like an option. Write ./{dashed}", file=sys.stderr)
        return 2
    try:
        args = ap.parse_args(args_in)
    except SystemExit as exc:
        return 2 if exc.code else 0

    if args.sub == "list":
        rows = list_effects(family=args.family, role=args.role, inputs=args.inputs)
        print(json.dumps({"count": len(rows), "effects": rows}, indent=1, ensure_ascii=False))
        return 0
    if len(args.paths) > 2:
        print("eyecanndy effect: give INPUT and OUTPUT. A name with spaces needs quotes; the second clip goes after --second", file=sys.stderr)
        return 2

    res = apply_effect(
        args.id,
        args.paths[0] if len(args.paths) == 2 else None,
        args.paths[-1],
        second=args.second,
        text=args.text,
        duration=args.duration,
        offset=args.offset,
        key_color=args.key_color,
        dry_run=args.dry_run,
        run_qc=args.qc,
        allow_silent=args.allow_silent,
        timeout_s=args.timeout,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False, allow_nan=False))
    return int(res["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
