"""The one place that starts FFmpeg and FFprobe and says what a video file really is.

Every command reads a clip through `probe()`, so size, rotation, frame rate, colour and
sound mean the same thing everywhere.
"""

from __future__ import annotations

import contextlib
import functools
import json
import math
import os
import platform
import re
import shutil
import subprocess
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from eyecanndy.errors import UserError

HDR_TRANSFERS = {"arib-std-b67": "HLG", "smpte2084": "PQ"}
STANDARD_RATES = tuple(
    Fraction(r) for r in ("24000/1001", "24", "25", "30000/1001", "30", "48", "50", "60000/1001", "60", "100", "120000/1001", "120")
)
MAX_RATE = 120

# H.264 that phones, browsers and social apps can play.
H264_COMPAT = ["-pix_fmt", "yuv420p", "-movflags", "+faststart"]
# Says in the file which colours were meant; without it players guess. It is the last filter of a chain, because
# FFmpeg 8 and newer ignore the output options -color_primaries and -color_trc.
BT709 = "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"
# Sound for the same players. The method is named, because the default of FFmpeg 9.1 can hang on some sounds and the
# default of 6.1 lifts peaks above the limit of the sound check.
AAC = ("-c:a", "aac", "-aac_coder", "fast", "-b:a", "192k")

_INSTALL = {
    "Linux": {"ffmpeg": "apt install ffmpeg (as administrator)", "node": "https://nodejs.org"},
    "Darwin": {"ffmpeg": "brew install ffmpeg-full, then add $(brew --prefix ffmpeg-full)/bin to PATH", "node": "brew install node"},
    "Windows": {"ffmpeg": "winget install Gyan.FFmpeg", "node": "winget install OpenJS.NodeJS"},
}


class ToolMissing(UserError):
    """A program this command needs is not installed."""


def install_hint(tool: str) -> str:
    tool = "ffmpeg" if tool == "ffprobe" else tool
    return _INSTALL.get(platform.system(), _INSTALL["Linux"]).get(tool, "")


def require(*tools: str) -> None:
    """Stop with a clear message when a program is missing, before any work starts."""
    missing = [t for t in tools if not shutil.which(t)]
    if missing:
        hint = install_hint(missing[0])
        raise ToolMissing(f"{' and '.join(missing)} not found on PATH" + (f". Install: {hint}" if hint else ""))


def run(
    cmd: Sequence[str | os.PathLike], *, timeout: float | None = None, env: dict | None = None, cwd: Path | None = None
) -> subprocess.CompletedProcess:
    """Run a program without a shell.

    It never reads the caller's standard input (a shell loop over a file list keeps its list)
    and never fails on bytes that are not UTF-8 (old cameras write such metadata).
    """
    argv = [os.fspath(c) for c in cmd]
    try:
        return subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            cwd=cwd,
            check=False,
        )
    except FileNotFoundError:
        require(argv[0])
        raise


def run_ok(cmd: Sequence[str | os.PathLike], what: str, *, timeout: float | None = None) -> subprocess.CompletedProcess:
    """`run`, but a failure becomes one readable error that starts with FFmpeg's first complaint."""
    r = run(cmd, timeout=timeout)
    if r.returncode != 0:
        raise UserError(f"{what} failed: {first_error(r.stderr) or f'exit code {r.returncode}'}")
    return r


def write(cmd: Sequence[str | os.PathLike], out: Path, what: str) -> None:
    """`run_ok` for a command whose last word would be `out`. The file is swapped in when it is complete, so a run that fails leaves an older one as it was."""
    half = out.with_name(f".{out.stem}.{os.getpid()}.partial{out.suffix}")
    try:
        run_ok([*cmd, arg(half)], what)
        half.replace(out)
    except OSError as exc:
        raise UserError(f"{what} failed: {exc.strerror or exc}") from exc
    finally:
        with contextlib.suppress(OSError):
            half.unlink(missing_ok=True)


def first_error(stderr: str, limit: int = 400) -> str:
    """The first meaningful line of an FFmpeg log: the cause is at the top, not at the end."""
    lines = [re.sub(r"^(\[[^\]]*\]\s*)+", "", ln).strip() for ln in (stderr or "").splitlines()]
    return next((ln for ln in lines if ln), "")[:limit]


def arg(path: str | os.PathLike) -> str:
    """A path FFmpeg cannot mistake for an option ("-x.mp4") or a protocol ("a:b.mp4")."""
    return str(Path(path).absolute())


@dataclass(frozen=True)
class AudioStream:
    index: int
    codec: str | None
    channels: int
    duration_s: float | None


@dataclass(frozen=True)
class VideoInfo:
    """What a viewer sees and hears, plus what is stored in the file."""

    path: Path
    codec: str | None
    coded_width: int
    coded_height: int
    rotation: int  # degrees the player turns the picture clockwise: 0, 90, 180 or 270
    width: int  # as shown: after rotation and non-square pixels
    height: int
    rate: Fraction  # the constant frame rate to work at
    avg_fps: float | None
    duration_s: float | None
    frames: int | None
    pix_fmt: str | None
    color_transfer: str | None
    color_space: str | None
    color_primaries: str | None
    color_range: str | None
    audio: tuple[AudioStream, ...]

    @property
    def fps(self) -> float:
        return float(self.rate)

    @property
    def rate_arg(self) -> str:
        """The frame rate as FFmpeg reads it without rounding, for example 30000/1001."""
        return str(self.rate)

    @property
    def has_audio(self) -> bool:
        return bool(self.audio)

    @property
    def hdr(self) -> str | None:
        """"HLG" or "PQ" for a high dynamic range clip, otherwise None."""
        return HDR_TRANSFERS.get(self.color_transfer or "")

    @property
    def matrix(self) -> str:
        """The colour matrix to decode with, as FFmpeg's scale filter names it.

        An untagged file means BT.709 in HD and BT.601 below, as players assume.
        """
        known = {"bt709": "bt709", "smpte170m": "bt601", "bt470bg": "bt601", "fcc": "fcc", "smpte240m": "smpte240m", "bt2020nc": "bt2020"}
        if self.color_space in known:
            return known[self.color_space]
        return "bt709" if min(self.coded_width, self.coded_height) >= 720 else "bt601"


def _fraction(raw: str | None) -> Fraction | None:
    try:
        f = Fraction(raw or "")
    except (ValueError, ZeroDivisionError):
        return None
    return f if f > 0 else None


def _float(raw: object) -> float | None:
    try:
        v = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0 else None


def pick_rate(real: Fraction | None, avg: Fraction | None) -> Fraction:
    """One constant rate for a clip.

    `r_frame_rate` is the rate FFmpeg writes, but some files report a clock instead of a
    rate (1000 or 90000). Then the nearest usual rate at or above the average is taken.
    """
    if real and real <= MAX_RATE:
        return real
    if avg:
        return next((r for r in STANDARD_RATES if r >= avg * Fraction(98, 100)), STANDARD_RATES[-1])
    return Fraction(60)


def is_url(raw: str | os.PathLike) -> bool:
    """True for web addresses, also after pathlib has folded "https://" into "https:/"."""
    return bool(re.match(r"^[A-Za-z][A-Za-z0-9+.-]+:/", os.fspath(raw))) and not re.match(r"^[A-Za-z]:[\\/]", os.fspath(raw))


def probe(path: str | os.PathLike, *, timeout: float = 60) -> VideoInfo:
    """Read a video file's header. Raises `UserError` that says what is wrong with the file."""
    if is_url(path):
        raise UserError(f"only local files are read, not web addresses: {path}")
    p = Path(path)
    if not p.exists():
        raise UserError(f"file not found: {p}")
    if p.is_dir():
        raise UserError(f"this is a folder, not a video: {p}")
    if p.stat().st_size == 0:
        raise UserError(f"the file is empty: {p}")
    require("ffprobe")
    try:
        r = run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", arg(p)], timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise UserError(f"ffprobe gave no answer in {timeout:g} s: {p}") from exc
    if r.returncode != 0:
        raise UserError(f"not a readable video: {p} ({first_error(r.stderr) or 'ffprobe could not open it'})")
    try:
        data = json.loads(r.stdout or "{}")
    except ValueError as exc:
        raise UserError(f"not a readable video: {p}") from exc
    streams = data.get("streams") or []
    pictures = [s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")]
    video = pictures[0] if pictures else {}
    w, h = int(video.get("width") or 0), int(video.get("height") or 0)
    if w <= 0 or h <= 0:
        raise UserError(f"no video picture in this file: {p}")
    fmt = data.get("format") or {}
    sar = _fraction(str(video.get("sample_aspect_ratio") or "").replace(":", "/")) or Fraction(1)
    rotation = _rotation(video)
    shown_w, shown_h = round(w * sar), h
    if rotation in (90, 270):
        shown_w, shown_h = shown_h, shown_w
    avg = _fraction(video.get("avg_frame_rate"))
    frames = _float(video.get("nb_frames"))
    whole = _float(fmt.get("duration"))
    return VideoInfo(
        path=p,
        codec=video.get("codec_name"),
        coded_width=w,
        coded_height=h,
        rotation=rotation,
        width=shown_w,
        height=shown_h,
        rate=pick_rate(_fraction(video.get("r_frame_rate")), avg),
        avg_fps=round(float(avg), 6) if avg else None,
        duration_s=_float(video.get("duration")) or whole,
        frames=int(frames) if frames else None,
        pix_fmt=video.get("pix_fmt"),
        color_transfer=video.get("color_transfer"),
        color_space=video.get("color_space"),
        color_primaries=video.get("color_primaries"),
        color_range=video.get("color_range"),
        audio=tuple(
            AudioStream(int(s.get("index") or 0), s.get("codec_name"), int(s.get("channels") or 0), _float(s.get("duration")) or whole)
            for s in streams
            if s.get("codec_type") == "audio"
        ),
    )


def _rotation(stream: dict) -> int:
    for side in stream.get("side_data_list") or []:
        if "rotation" in side:
            return round(-float(side["rotation"])) % 360  # ffprobe counts anticlockwise
    try:
        return round(float((stream.get("tags") or {}).get("rotate") or 0)) % 360
    except ValueError:
        return 0


@functools.cache
def filters() -> frozenset[str]:
    """Names of the filters the installed FFmpeg has. Builds differ: Homebrew's plain ffmpeg has no drawtext."""
    require("ffmpeg")
    out = run(["ffmpeg", "-hide_banner", "-filters"]).stdout
    return frozenset(re.findall(r"^\s*[A-Z.|]{2,3}\s+(\w+)\s+\S*->\S*", out, flags=re.MULTILINE))


def missing_filters(names: Iterable[str]) -> list[str]:
    return sorted(set(names) - filters())


def ffmpeg_version() -> str | None:
    if not shutil.which("ffmpeg"):
        return None
    m = re.match(r"ffmpeg version (\S+)", run(["ffmpeg", "-version"]).stdout)
    return m.group(1) if m else "unknown"


# HDR to SDR. 203 nits is the level BT.2408 gives white paper. The mobius curve leaves everything
# below 70 % untouched and bends only the highlights. tests/test_media.py checks it on known colours.
HDR_FILTERS = ("zscale", "tonemap")
_TO_SDR = (
    "zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=mobius:param=0.7:desat=0:peak=5,"
    "zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
)


def sdr_filter(info: VideoInfo) -> str | None:
    """Filter chain that turns an HDR clip (recent iPhones record HLG) into BT.709, or None for an SDR clip."""
    if not info.hdr:
        return None
    lacking = missing_filters(HDR_FILTERS)
    if lacking:
        raise UserError(
            f"{info.path.name} is an HDR clip ({info.hdr}) and this FFmpeg cannot convert it (no {' and '.join(lacking)} filter). "
            f"Export it as SDR, or install a fuller FFmpeg: {install_hint('ffmpeg')}"
        )
    return _TO_SDR
