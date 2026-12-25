"""Prepare a raw video clip: extract frames, generate person matte, detect faces, and word timings."""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

from eyecanndy import core, faces, media, preflight, station
from eyecanndy.errors import UserError


def prep(
    inp: str,
    out: Path,
    start: float,
    end: float,
    size: str,
    crop: str | None,
    fc: str | None,
    whisper: str | None = None,
    matte_model: str | None = None,
    language: str | None = None,
    fps: float = 30,
    broll: bool = False,
    words: list[dict] | None = None,
) -> dict:
    import numpy as np
    from PIL import Image, ImageFilter

    if not broll:
        preflight.require_ml(speech=words is None)
        from rembg import new_session, remove
    if not broll and words is None:
        from faster_whisper import WhisperModel

        from eyecanndy.autoedit import pcm16k, screen_asr

    media.require("ffmpeg")
    wanted = re.fullmatch(r"([1-9]\d*)x([1-9]\d*)", size)
    if not wanted or int(wanted[1]) % 2 or int(wanted[2]) % 2:
        raise UserError(f"size must be WIDTHxHEIGHT with two even numbers, for example 1080x1920, not {size}")
    if not 1 <= fps <= media.MAX_RATE:
        raise UserError(f"fps must be between 1 and {media.MAX_RATE}, not {fps:g}")
    if not 0 <= start < end < float("inf"):
        raise UserError(f"start must be 0 or more and end must come after it, not start {start:g} and end {end:g}")
    w, h = int(wanted[1]), int(wanted[2])
    clip = media.probe(inp)
    if clip.duration_s and start >= clip.duration_s:
        raise UserError(f"{clip.path.name} is {clip.duration_s:.2f} s long, so there is nothing at start {start:g} s")
    to_sdr = media.sdr_filter(clip)
    if not broll and not clip.has_audio:
        raise UserError(f"{clip.path.name} has no sound, so there is no speech to work with. For footage without speech, pass --broll.")

    out.mkdir(parents=True, exist_ok=True)
    base, words_file, receipt_file = (core.inside(out, name) for name in ("base.mp4", "words.json", "prep_receipt.json"))
    frames, mattes = core.empty_frames(out, "frames"), core.empty_frames(out, "matte")
    for old in (receipt_file, core.inside(out, "faces.json")):
        old.unlink(missing_ok=True)  # they describe the clip that was here before
    # Everything after this step is BT.709. The colours are read as the clip means them, not as base.mp4 would
    # suggest: a small copy of an untagged HD clip looks like SD.
    to_709 = "" if to_sdr else f":in_color_matrix={clip.matrix}:out_color_matrix=bt709:out_range=tv:{core.EXACT_COLOURS}"
    fit = (
        f"scale=w='round(max({w},{h}*dar))':h='round(max({h},{w}/dar))'{to_709},setsar=1,crop={w}:{h},fps={fps}:start_time=0"
        + (f",{to_sdr}" if to_sdr else "")
        + f",{media.BT709}"
    )
    vargs = ["-filter_complex", f"{fc};[v]{fit}[vo]", "-map", "[vo]"] if fc else ["-map", "0:V:0", "-vf", (f"crop={crop}," if crop else "") + fit]
    media.run_ok(
        [
            "ffmpeg", "-v", "error", "-y", "-ss", str(start), "-to", str(end), "-i", media.arg(inp), *vargs, "-map", "0:a:0?",
            "-c:v", "libx264", "-crf", "12", *media.H264_COMPAT, *media.AAC, media.arg(base),
        ],
        f"preparing {clip.path.name}",
    )
    receipt: dict = {"size": [w, h], "fps": fps, "mode": "broll" if broll else "speaker"}
    if to_sdr:
        receipt["hdr_input"] = clip.color_transfer
        warning = (
            f"{clip.path.name} is an HDR clip ({clip.hdr}). Its colours were converted to SDR, so very bright areas can look a little different. "
            "Compare a still with your clip before you publish."
        )
        receipt["warnings"] = [warning]

    cfg = station.load()
    if broll:
        words_file.write_text("[]", encoding="utf-8")
        receipt["asr"] = {"skipped": True, "reason": "broll", "words": 0, "warnings": []}
    elif words is not None:
        words_file.write_text(json.dumps(words, indent=1), encoding="utf-8")
        receipt["asr"] = {"skipped": True, "reason": "the words were given", "words": len(words), "warnings": []}
    else:
        t0 = time.time()
        if cfg["whisper"]["device"] == "cuda":
            station.cuda_preload()
        whisper = whisper or cfg["whisper"]["model"]
        model = WhisperModel(whisper, device=cfg["whisper"]["device"], compute_type=cfg["whisper"]["compute_type"])
        pcm = pcm16k(base)
        segs, info = model.transcribe(
            np.frombuffer(pcm, dtype=np.float32).copy(),
            word_timestamps=True,
            language=language,
            vad_filter=False,
        )
        words = [
            {"w": x.word.strip(), "t0": round(x.start, 3), "t1": round(x.end, 3), "p": round(x.probability, 3)}
            for s in segs
            for x in s.words or []
        ]
        words, asr_warnings = screen_asr(words, pcm)
        words_file.write_text(json.dumps(words, indent=1), encoding="utf-8")
        receipt["asr"] = {
            "model": whisper,
            "language": info.language,
            "language_probability": round(info.language_probability, 3),
            "words": len(words),
            "seconds": round(time.time() - t0, 1),
            "note": "draft timings; review proper nouns before delivery",
            "warnings": asr_warnings,
        }

    media.run_ok(
        ["ffmpeg", "-v", "error", "-y", "-i", media.arg(base), "-vf", f"scale=in_color_matrix=bt709:in_range=tv:out_range=pc:{core.EXACT_COLOURS},format=rgb24", core.numbered(frames)],
        f"reading the frames of {clip.path.name}",
    )
    files = core.frame_files(frames)
    if not files:
        raise UserError(f"{clip.path.name} has no picture between start {start:g} s and end {end:g} s")
    receipt["faces"] = {"measured": False, "reason": "skipped in broll mode"} if broll else faces.measure(out)
    if broll:
        blank_matte = Image.new("L", (w, h), 0)
        for f in files:
            blank_matte.save(mattes / f.name)
        receipt["matte"] = {"mode": "broll_empty", "frames": len(files)}
    else:
        if cfg["matte"]["providers"][0] != "CPUExecutionProvider":
            station.cuda_preload()
        matte_model = matte_model or cfg["matte"]["model"]
        try:
            session = new_session(matte_model, providers=cfg["matte"]["providers"])
        except TypeError:
            session = new_session(matte_model)
        prev, flicker, t0 = None, [], time.time()
        for f in files:
            side = int(cfg["matte"].get("size", 512))
            small = Image.open(f).convert("RGB").resize((int(w * side / h), side))
            m = np.asarray(remove(small, session=session, only_mask=True), dtype=np.float32) / 255
            if prev is not None:
                flicker.append(float(np.abs(m - prev).mean()))
                m = 0.55 * prev + 0.45 * m
            prev = m
            Image.fromarray((m * 255).astype(np.uint8)).resize((w, h), Image.BICUBIC).filter(
                ImageFilter.GaussianBlur(1.5)
            ).save(mattes / f.name)
        receipt["matte"] = {
            "model": matte_model,
            "frames": len(files),
            "seconds_per_frame": round((time.time() - t0) / max(len(files), 1), 3),
            "flicker_mean": round(float(np.mean(flicker)), 4) if flicker else 0.0,
        }
    receipt_file.write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    return receipt


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eyecanndy.prep", description=__doc__.splitlines()[0])
    ap.add_argument("inp", help="the video to prepare; it is only read")
    ap.add_argument("out", type=Path, help="folder for the frames, the word timings and the receipt; stills and build need it")
    ap.add_argument("--start", type=float, default=0.0, help="first second to use (default: 0)")
    ap.add_argument("--end", type=float, required=True, help="second to stop at")
    ap.add_argument("--size", default="1080x1350", help="WIDTHxHEIGHT of the finished video in pixels, both even (default: 1080x1350)")
    ap.add_argument("--crop", help="part of the picture to use, as WIDTH:HEIGHT:X:Y (default: the largest part of this shape, from the middle)")
    ap.add_argument("--fc", help="FFmpeg filter graph to use instead of the crop; it reads [0:v] and ends in [v]")
    ap.add_argument("--whisper", default=None, help="speech model (default: the one in the machine settings, small without them)")
    ap.add_argument("--matte", default=None, help="model that finds the person (default: the one in the machine settings, u2net_human_seg without them)")
    ap.add_argument("--fps", type=float, default=30, help="frames per second of the finished video (default: 30)")
    ap.add_argument("--language", default=None, help="spoken language, for example tr or en (default: found from the sound)")
    ap.add_argument("--broll", action="store_true", help="for clips without a speaker: skip the word timings and the search for the person")
    a = ap.parse_args(argv)
    print(
        json.dumps(
            prep(a.inp, a.out, a.start, a.end, a.size, a.crop, a.fc, a.whisper, a.matte, a.language, a.fps, broll=a.broll)
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
