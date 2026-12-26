"""Sound last: fit a licensed music track or synthesized original bed to locked cut timestamps."""

from __future__ import annotations

import json
import math
import re
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from eyecanndy import media
from eyecanndy.errors import UserError

if TYPE_CHECKING:
    import numpy as np

SR_ANALYSIS = 11025
ANALYSE_S = 600  # the beat grid of a one-hour mix would need several gigabytes of memory
QUIET_LUFS = -40.0  # a finished track measures about -20 to -6
HOP = 256
WIN = 1024
HIT_S = 0.035
DRUM_KNEE = 0.25


def resolve(raw: str | None, *folders: Path) -> str | None:
    """What a `--music` value or the `Music:` line of a brief stands for: None, "synth" or the full path of a track.

    A relative path is looked up in `folders`, in that order, otherwise in the current folder.
    The track itself may lie anywhere on the disk.
    """
    text = str(raw or "").strip()
    if text.lower() in ("", "none"):
        return None
    if text.lower() == "synth":
        return "synth"
    if media.is_url(text):
        raise UserError(f"music must be a local file, not a web address: {text}")
    places = folders or (Path.cwd(),)
    found = next((p for p in (folder / Path(text).expanduser() for folder in places) if p.is_file()), None)
    if found is None:
        looked = " and ".join(dict.fromkeys(str(p.resolve()) for p in places))
        raise UserError(f"music track not found: {text}" + (f" (looked in {looked})" if len(places) > 1 else ""))
    return str(found.resolve())


def measure(src: str | None) -> dict | None:
    """What a receipt says about the music. Silence measures -70 LUFS, the lowest value of the scale."""
    if src in (None, "synth"):
        return {"src": src} if src else None
    head = media.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_type:format=duration", "-of", "json", media.arg(src)])
    if head.returncode:
        raise UserError(f"this music track cannot be read: {src} ({media.first_error(head.stderr)})")
    found = json.loads(head.stdout)
    if not found.get("streams"):
        raise UserError(f"this music track has no sound: {src}")
    heard = media.run(["ffmpeg", "-hide_banner", "-nostats", "-i", media.arg(src), "-vn", "-af", "ebur128=dualmono=true:framelog=verbose", "-f", "null", "-"])
    level = re.findall(r"^\s*I:\s+(-?[\d.]+) LUFS", heard.stderr, flags=re.MULTILINE)
    if heard.returncode or not level:
        raise UserError(f"this music track cannot be played: {src}")
    return {"src": src, "loudness_lufs": float(level[-1]), "seconds": round(float((found.get("format") or {}).get("duration") or 0), 2)}


def quiet_warning(track: dict | None) -> list[str]:
    if not track or track.get("loudness_lufs", 0.0) >= QUIET_LUFS:
        return []
    name = Path(track["src"]).name
    return [f"The music track {name} is silent or very quiet ({track['loudness_lufs']:g} LUFS; finished music is near -14). You will hardly hear it in the video. Choose another track or make it louder first."]


def load_mono(path: Path, sr: int = SR_ANALYSIS) -> np.ndarray:
    """The first ten minutes of a track as one channel."""
    import numpy as np

    with tempfile.TemporaryDirectory(prefix="eyecanndy_music_") as tmp:
        raw = Path(tmp) / "mono.raw"
        media.run_ok(
            ["ffmpeg", "-v", "error", "-i", media.arg(path), "-t", str(ANALYSE_S), "-ac", "1", "-ar", str(sr), "-f", "s16le", raw],
            f"Reading the music track {Path(path).name}",
        )
        return np.fromfile(raw, dtype=np.int16).astype(np.float32) / 32768.0


def onset_envelope(x: np.ndarray, sr: int = SR_ANALYSIS) -> tuple[np.ndarray, float]:
    import numpy as np

    if len(x) < WIN:
        return np.zeros(1), HOP / sr
    n = 1 + (len(x) - WIN) // HOP
    frames = np.lib.stride_tricks.as_strided(x, (n, WIN), (x.strides[0] * HOP, x.strides[0]))
    mag = np.log1p(10 * np.abs(np.fft.rfft(frames * np.hanning(WIN), axis=1)))
    flux = np.maximum(0.0, np.diff(mag, axis=0)).sum(axis=1)
    flux = np.concatenate([[0.0], flux])
    flux -= np.convolve(flux, np.ones(16) / 16, mode="same")
    flux = np.maximum(flux, 0.0)
    return flux / (flux.max() or 1.0), HOP / sr


def tempo_beats(env: np.ndarray, hop_s: float, lo: float = 70.0, hi: float = 180.0) -> tuple[float, list[float]]:
    import numpy as np

    e = env - env.mean()
    ac = np.correlate(e, e, mode="full")[len(e) - 1 :]
    best, best_lag = -1.0, None
    for lag in range(max(1, int(60 / hi / hop_s)), int(60 / lo / hop_s) + 1):
        if lag >= len(ac):
            break
        bpm = 60 / (lag * hop_s)
        w = math.exp(-0.5 * (math.log2(bpm / 120) / 0.9) ** 2)
        score = ac[lag] * w
        if score > best:
            best, best_lag = score, lag
    if best_lag is None:
        return 0.0, []
    lag = float(best_lag)
    if 1 <= best_lag < len(ac) - 1:
        a, b, c = ac[best_lag - 1], ac[best_lag], ac[best_lag + 1]
        den = a - 2 * b + c
        if den:
            lag += 0.5 * (a - c) / den
    period = lag * hop_s
    phases = np.arange(0.0, period, hop_s)
    sums = [
        env[
            np.clip(
                np.round((p + np.arange(0, len(env) * hop_s - p, period)) / hop_s).astype(int),
                0,
                len(env) - 1,
            )
        ].sum()
        for p in phases
    ]
    p0 = float(phases[int(np.argmax(sums))]) + WIN / 2 * hop_s / HOP
    beats = [round(p0 + k * period, 4) for k in range(int((len(env) * hop_s - p0) / period) + 1)]
    return round(60 / period, 2), beats


def _score(times: list[float], grid: list[float]) -> tuple[float, int]:
    if not grid or not times:
        return 0.0, 0
    d = [min(abs(g - t) for g in grid) for t in times]
    return sum(math.exp(-((x / HIT_S) ** 2)) for x in d), sum(1 for x in d if x <= HIT_S)


def fit_offset(beats: list[float], cuts: list[float], duration: float, track_s: float) -> dict:
    room = track_s - duration
    best = {"offset": 0.0, "score": -1.0, "hits": 0}
    cands = sorted({round(x - c, 4) for x in beats for c in cuts if 0 <= x - c <= room} | {0.0})
    for o in cands:
        s, h = _score([c + o for c in cuts], beats)
        if s > best["score"] + 1e-9:
            best = {"offset": o, "score": round(s, 3), "hits": h}
    return best


def fit_grid(cuts: list[float], duration: float, lo: float = 88.0, hi: float = 128.0) -> dict:
    best = {"bpm": 108.0, "phase": 0.0, "score": -1.0, "hits": 0}
    for step in range(round((hi - lo) * 2) + 1):
        bpm = lo + step / 2
        period = 60 / bpm
        for c in cuts or [0.0]:
            phase = c % period
            grid = [phase + period * k for k in range(-1, int(duration / period) + 2)]
            s, h = _score(cuts, grid)
            better = s > best["score"] + 1e-9 or (
                abs(s - best["score"]) <= 1e-9 and abs(bpm - 108) < abs(best["bpm"] - 108)
            )
            if better:
                best = {"bpm": float(bpm), "phase": round(float(phase), 4), "score": round(s, 3), "hits": h}
    return best


def synth_bed(duration: float, bpm: float, phase: float, sr: int = 48000, seed: int = 7) -> np.ndarray:
    """Synthesize a clean original background bed matched to the cut's beat grid."""
    import numpy as np

    rng = np.random.default_rng(seed)
    n = int(duration * sr) + 1
    out = np.zeros((n, 2), dtype=np.float32)
    drums = np.zeros((n, 2), dtype=np.float32)
    period = 60 / bpm
    t_axis = np.arange(n) / sr

    def put(start: float, sig: np.ndarray, pan: float = 0.0, bus: np.ndarray | None = None) -> None:
        bus = out if bus is None else bus
        i = round(start * sr)
        if i >= n or i + len(sig) <= 0:
            return
        a, b = max(0, i), min(n, i + len(sig))
        s = sig[a - i : b - i]
        bus[a:b, 0] += s * (1 - max(0.0, pan))
        bus[a:b, 1] += s * (1 + min(0.0, pan))

    k_t = np.arange(int(0.35 * sr)) / sr
    kick = np.sin(2 * np.pi * np.cumsum(45 + 75 * np.exp(-k_t * 28)) / sr) * np.exp(-k_t * 9)
    c_t = np.arange(int(0.18 * sr)) / sr
    clap = rng.standard_normal(len(c_t)) * np.exp(-c_t * 30) * 0.35
    clap = np.convolve(clap, np.array([1, -0.9]), mode="same") * np.minimum(1, c_t / 0.002)
    h_t = np.arange(int(0.05 * sr)) / sr
    hat = np.diff(rng.standard_normal(len(h_t) + 1)) * np.exp(-h_t * 90) * 0.08 * np.minimum(1, h_t / 0.001)
    roots = [110.0, 87.31, 130.81, 98.0]
    chords = [
        (220.0, 261.63, 329.63),
        (174.61, 220.0, 261.63),
        (261.63, 329.63, 392.0),
        (196.0, 246.94, 293.66),
    ]
    first = phase - period * math.ceil(phase / period)
    k, t = 0, first
    while t < duration:
        beat = k % 4
        put(t, 0.55 * kick, bus=drums)
        if beat in (1, 3):
            put(t, clap, pan=0.1, bus=drums)
        put(t, hat, pan=-0.3, bus=drums)
        put(t + period / 2, 0.7 * hat, pan=0.3, bus=drums)
        if beat == 0:
            bar = (k // 4) % 4
            ln = int(4 * period * sr)
            b_t = np.arange(ln) / sr
            env = np.minimum(1, b_t / 0.02) * np.exp(-b_t * 1.2)
            put(t, 0.18 * np.sin(2 * np.pi * roots[bar] * b_t) * env)
            pad_env = np.minimum(1, b_t / 0.4) * np.minimum(1, (ln / sr - b_t) / 0.3)
            pad = sum(np.sin(2 * np.pi * f * b_t + 0.3 * np.sin(2 * np.pi * 0.2 * b_t)) for f in chords[bar])
            put(t, 0.035 * pad * pad_env, pan=-0.15)
            put(t, 0.035 * pad * pad_env, pan=0.15)
        k += 1
        t = first + k * period
    out += DRUM_KNEE * np.tanh(drums / DRUM_KNEE)
    fade = np.minimum(1, t_axis / 0.3) * np.minimum(1, np.maximum(0, duration - t_axis) / 0.8)
    out *= fade[:, None]
    peak = float(np.abs(out).max()) or 1.0
    return (out / peak * 0.9).astype(np.float32)


def write_wav(path: Path, stereo: np.ndarray, sr: int = 48000) -> None:
    import wave

    import numpy as np

    pcm = (np.clip(stereo, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def plan_music(src: str, cuts: list[float], duration: float) -> dict:
    """The plan's music entry for a value that `resolve` returned."""
    if src == "synth":
        g = fit_grid(cuts, duration)
        return {"src": "synth", "bpm": g["bpm"], "phase": g["phase"], "offset": 0.0, "cuts": len(cuts), "cuts_on_beat": g["hits"]}
    x = load_mono(Path(src))
    env, hop = onset_envelope(x)
    bpm, beats = tempo_beats(env, hop)
    fit = fit_offset(beats, cuts, duration, len(x) / SR_ANALYSIS)
    return {"src": src, "bpm": bpm, "offset": fit["offset"], "cuts": len(cuts), "cuts_on_beat": fit["hits"]}
