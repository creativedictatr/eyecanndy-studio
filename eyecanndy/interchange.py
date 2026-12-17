"""Timeline interchange exporters: CMX3600 EDL, FCPXML 1.10, and OpenTimelineIO JSON."""

from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path
from xml.sax.saxutils import quoteattr


def _frames(keep: list[list[float]], fps: int) -> list[tuple[int, int]]:
    return [(round(a * fps), round(b * fps)) for a, b in keep if round(b * fps) > round(a * fps)]


def _tc(frames: int, fps: int) -> str:
    s, f = divmod(frames, fps)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}:{f:02d}"


def to_edl(keep: list[list[float]], fps: int, clip_name: str, title: str = "EYECANNDY_CUT") -> str:
    lines = [f"TITLE: {title}", "FCM: NON-DROP FRAME", ""]
    rec = 0
    for n, (a, b) in enumerate(_frames(keep, fps), start=1):
        d = b - a
        lines.append(
            f"{n:03d}  AX       AA/V  C        {_tc(a, fps)} {_tc(b, fps)} {_tc(rec, fps)} {_tc(rec + d, fps)}"
        )
        lines.append(f"* FROM CLIP NAME: {clip_name}")
        lines.append("")
        rec += d
    return "\n".join(lines)


def _r(frames: int, fps: int) -> str:
    q = Fraction(frames, fps)
    return f"{q.numerator}/{q.denominator}s" if q.denominator != 1 else f"{q.numerator}s"


def to_fcpxml(
    keep: list[list[float]],
    fps: int,
    src: str,
    width: int,
    height: int,
    src_duration: float,
    name: str = "EyecanndyCut",
) -> str:
    segs = _frames(keep, fps)
    total = sum(b - a for a, b in segs)
    url = Path(src).resolve().as_uri() if not src.startswith("file://") else src
    clip = Path(src).name
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<!DOCTYPE fcpxml>",
        '<fcpxml version="1.10">',
        "  <resources>",
        f'    <format id="r1" frameDuration="1/{fps}s" width="{width}" height="{height}"/>',
        (
            f'    <asset id="r2" name={quoteattr(clip)} start="0s" duration="{_r(round(src_duration * fps), fps)}"'
            ' hasVideo="1" hasAudio="1" format="r1">'
        ),
        f'      <media-rep kind="original-media" src={quoteattr(url)}/>',
        "    </asset>",
        "  </resources>",
        "  <library>",
        f"    <event name={quoteattr(name)}>",
        f"      <project name={quoteattr(name)}>",
        f'        <sequence format="r1" duration="{_r(total, fps)}" tcStart="0s" tcFormat="NDF">',
        "          <spine>",
    ]
    rec = 0
    for a, b in segs:
        out.append(
            f'            <asset-clip ref="r2" name={quoteattr(clip)} offset="{_r(rec, fps)}"'
            f' start="{_r(a, fps)}" duration="{_r(b - a, fps)}" tcFormat="NDF"/>'
        )
        rec += b - a
    out += ["          </spine>", "        </sequence>", "      </project>", "    </event>", "  </library>", "</fcpxml>"]
    return "\n".join(out) + "\n"


def to_otio(keep: list[list[float]], fps: int, src: str, name: str = "EyecanndyCut") -> str:
    url = Path(src).resolve().as_uri() if not src.startswith("file://") else src

    def rt(v: int) -> dict:
        return {"OTIO_SCHEMA": "RationalTime.1", "rate": fps, "value": v}

    def track(kind: str) -> dict:
        clips = [
            {
                "OTIO_SCHEMA": "Clip.2",
                "name": f"{Path(src).name} {n}",
                "source_range": {"OTIO_SCHEMA": "TimeRange.1", "start_time": rt(a), "duration": rt(b - a)},
                "media_references": {"DEFAULT_MEDIA": {"OTIO_SCHEMA": "ExternalReference.1", "target_url": url}},
                "active_media_reference_key": "DEFAULT_MEDIA",
                "effects": [],
                "markers": [],
                "metadata": {},
            }
            for n, (a, b) in enumerate(_frames(keep, fps), start=1)
        ]
        return {"OTIO_SCHEMA": "Track.1", "name": kind, "kind": kind, "children": clips, "metadata": {}}

    tl = {
        "OTIO_SCHEMA": "Timeline.1",
        "name": name,
        "global_start_time": rt(0),
        "tracks": {"OTIO_SCHEMA": "Stack.1", "name": "tracks", "children": [track("Video"), track("Audio")]},
        "metadata": {"made_by": "Eyecanndy Studio"},
    }
    return json.dumps(tl, indent=1)


def write_all(
    cut: dict, fps: float, src: Path, width: int, height: int, src_duration: float, out: Path
) -> list[Path]:
    f = round(fps)
    if abs(fps - f) > 1e-6:
        return []
    paths = [out / "cut.edl", out / "cut.fcpxml", out / "cut.otio"]
    paths[0].write_text(to_edl(cut["keep"], f, src.name), encoding="utf-8")
    paths[1].write_text(to_fcpxml(cut["keep"], f, str(src), width, height, src_duration), encoding="utf-8")
    paths[2].write_text(to_otio(cut["keep"], f, str(src)), encoding="utf-8")
    return paths
