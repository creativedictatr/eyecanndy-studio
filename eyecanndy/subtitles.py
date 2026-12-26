"""Subtitle files (SRT and WebVTT) from the words of a finished cut."""

from __future__ import annotations

import html
from pathlib import Path

LINE = 42  # letters in a line, the usual limit for subtitles
LONGEST_S = 6.0
SHORTEST_S = 0.8  # shown at least this long, unless the next one starts earlier
PAUSE_S = 0.8  # a pause this long starts a new subtitle


def _lines(words: list[str]) -> list[str] | None:
    """The words in one line, or in two of similar length; None when they need more room."""
    text = " ".join(words)
    if len(text) <= LINE or len(words) == 1:
        return [text]
    pairs = [(" ".join(words[:k]), " ".join(words[k:])) for k in range(1, len(words))]
    fitting = [p for p in pairs if max(map(len, p)) <= LINE]
    return list(min(fitting, key=lambda p: abs(len(p[0]) - len(p[1])))) if fitting else None


def cues(words: list[dict]) -> list[dict]:
    groups: list[list[dict]] = []
    for w in words:
        now = groups[-1] if groups else []
        if (
            not now
            or now[-1]["w"].rstrip("\"'”’)").endswith((".", "!", "?", "…"))
            or w["t0"] - now[-1]["t1"] >= PAUSE_S
            or w["t1"] - now[0]["t0"] > LONGEST_S
            or _lines([x["w"] for x in [*now, w]]) is None
        ):
            groups.append([w])
        else:
            now.append(w)
    out = []
    for k, group in enumerate(groups):
        t0, t1 = group[0]["t0"], max(group[-1]["t1"], group[0]["t0"] + SHORTEST_S)
        if k + 1 < len(groups):
            t1 = min(t1, groups[k + 1][0]["t0"])
        out.append({"t0": t0, "t1": t1, "lines": _lines([w["w"] for w in group])})
    return out


def _clock(seconds: float, point: str) -> str:
    ms = round(seconds * 1000)
    return f"{ms // 3_600_000:02d}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d}{point}{ms % 1000:03d}"


def write(words: list[dict], folder: Path) -> list[Path]:
    """captions.srt and captions.vtt in `folder`. Without words, files of an earlier run are removed."""
    srt, vtt = folder / "captions.srt", folder / "captions.vtt"
    if not words:
        srt.unlink(missing_ok=True)
        vtt.unlink(missing_ok=True)
        return []
    shown = cues(words)
    srt.write_text("\n".join(f"{n}\n{_clock(c['t0'], ',')} --> {_clock(c['t1'], ',')}\n" + "\n".join(c["lines"]) + "\n" for n, c in enumerate(shown, 1)), encoding="utf-8")
    vtt.write_text("WEBVTT\n\n" + "\n".join(f"{_clock(c['t0'], '.')} --> {_clock(c['t1'], '.')}\n" + html.escape("\n".join(c["lines"]), quote=False) + "\n" for c in shown), encoding="utf-8")
    return [srt, vtt]
