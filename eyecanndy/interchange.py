"""Timeline interchange exporters: CMX3600 EDL, FCPXML 1.10, and OpenTimelineIO JSON."""

from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path
from xml.sax.saxutils import quoteattr

from eyecanndy import media
from eyecanndy.errors import UserError

NAME = "EyecanndyCut"
DROP_FRAME = {Fraction(30000, 1001): 2, Fraction(60000, 1001): 4}  # timecode numbers left out per minute


def spans(keep: list[list[float]], rate: Fraction, length: int) -> list[tuple[int, int]]:
    """First frame and end frame of each kept part, counted as autocut.render_cut does, and never beyond the last picture."""
    out = []
    for a, b in keep:
        first = round(a * rate)
        last = min(length, max(first + 1, round(b * rate)))
        if last > first:
            out.append((first, last))
    return out


def timecode(frame: int, rate: Fraction) -> str:
    base, drop = round(rate), DROP_FRAME.get(rate, 0)
    if drop:
        tens, rest = divmod(frame, base * 600 - drop * 9)
        frame += drop * (9 * tens + max(0, (rest - drop) // (base * 60 - drop)))
    s, f = divmod(frame, base)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}{';' if drop else ':'}{f:02d}"


def to_edl(parts: list[tuple[int, int]], rate: Fraction, info: media.VideoInfo, title: str = "EYECANNDY_CUT") -> str:
    lanes = "AA/V" if info.has_audio else "V"
    lines = [f"TITLE: {title}", f"FCM: {'DROP FRAME' if rate in DROP_FRAME else 'NON-DROP FRAME'}", ""]
    rec = 0
    for n, (a, b) in enumerate(parts, start=1):
        times = " ".join(timecode(f, rate) for f in (a, b, rec, rec + b - a))
        lines += [f"{n:03d}  AX       {lanes:<5} C        {times}", f"* FROM CLIP NAME: {info.path.name}", ""]
        rec += b - a
    return "\n".join(lines)


def to_fcpxml(parts: list[tuple[int, int]], rate: Fraction, info: media.VideoInfo, length: int, width: int, height: int) -> str:
    """`width` and `height` are the size of the finished video; the size of the footage is its own."""

    def at(frames: int) -> str:
        return f"{frames / rate}s"

    code = "DF" if rate in DROP_FRAME else "NDF"
    clip = quoteattr(info.path.name)
    sound = f' hasAudio="1" audioSources="1" audioChannels="{info.audio[0].channels}"' if info.has_audio else ""
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<!DOCTYPE fcpxml>",
        '<fcpxml version="1.10">',
        "  <resources>",
        f'    <format id="r1" frameDuration="{at(1)}" width="{width}" height="{height}"/>',
        f'    <format id="r2" frameDuration="{at(1)}" width="{info.width}" height="{info.height}"/>',
        f'    <asset id="r3" name={clip} start="0s" duration="{at(length)}" hasVideo="1"{sound} format="r2">',
        f'      <media-rep kind="original-media" src={quoteattr(info.path.resolve().as_uri())}/>',
        "    </asset>",
        "  </resources>",
        "  <library>",
        f'    <event name="{NAME}">',
        f'      <project name="{NAME}">',
        f'        <sequence format="r1" duration="{at(sum(b - a for a, b in parts))}" tcStart="0s" tcFormat="{code}">',
        "          <spine>",
    ]
    rec = 0
    for a, b in parts:
        out.append(f'            <asset-clip ref="r3" name={clip} offset="{at(rec)}" start="{at(a)}" duration="{at(b - a)}" tcFormat="{code}"/>')
        rec += b - a
    out += ["          </spine>", "        </sequence>", "      </project>", "    </event>", "  </library>", "</fcpxml>"]
    return "\n".join(out) + "\n"


def to_otio(parts: list[tuple[int, int]], rate: Fraction, info: media.VideoInfo, length: int) -> str:
    def rt(v: int) -> dict:
        return {"OTIO_SCHEMA": "RationalTime.1", "rate": float(rate), "value": v}

    def span(first: int, frames: int) -> dict:
        return {"OTIO_SCHEMA": "TimeRange.1", "start_time": rt(first), "duration": rt(frames)}

    footage = {"OTIO_SCHEMA": "ExternalReference.1", "target_url": info.path.resolve().as_uri(), "available_range": span(0, length)}

    def track(kind: str) -> dict:
        clips = [
            {
                "OTIO_SCHEMA": "Clip.2",
                "name": f"{info.path.name} {n}",
                "source_range": span(a, b - a),
                "media_references": {"DEFAULT_MEDIA": footage},
                "active_media_reference_key": "DEFAULT_MEDIA",
                "effects": [],
                "markers": [],
                "metadata": {},
            }
            for n, (a, b) in enumerate(parts, start=1)
        ]
        return {"OTIO_SCHEMA": "Track.1", "name": kind, "kind": kind, "children": clips, "metadata": {}}

    tl = {
        "OTIO_SCHEMA": "Timeline.1",
        "name": NAME,
        "global_start_time": rt(0),
        "tracks": {"OTIO_SCHEMA": "Stack.1", "name": "tracks", "children": [track(k) for k in ("Video", "Audio")[: 1 + info.has_audio]]},
        "metadata": {"made_by": "Eyecanndy Studio"},
    }
    return json.dumps(tl, indent=1)


def write_all(cut: dict, fps: float, src: Path, width: int, height: int, src_duration: float, out: Path) -> list[Path]:
    """Write the cut for other editing programs. Returns the files written, or raises: it never leaves without a file.

    `fps` is the rate the cut was made at, `width` and `height` the size of the finished video. `src_duration` counts
    only when the footage does not say how many pictures it holds, because sound often lasts longer than the picture.
    """
    info = media.probe(src)
    rate = Fraction(fps).limit_denominator(1001)
    length = info.frames or round(src_duration * rate)
    parts = spans(cut["keep"], rate, length)
    if not parts:
        raise UserError(f"the cut keeps no picture of {info.path.name}, so there is no timeline to write")
    files = {
        "cut.fcpxml": to_fcpxml(parts, rate, info, length, width, height),
        "cut.otio": to_otio(parts, rate, info, length),
    }
    if rate <= 60 and rate in media.STANDARD_RATES:  # an EDL can only name whole rates and their 1000/1001 versions
        files = {"cut.edl": to_edl(parts, rate, info), **files}
    for name, text in files.items():
        (out / name).write_text(text, encoding="utf-8")
    return [out / name for name in files]
