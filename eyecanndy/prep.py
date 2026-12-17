"""Prepare a raw video clip: extract frames, generate person matte, detect faces, and word timings."""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

from eyecanndy import faces, station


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
) -> dict:
    import numpy as np
    from PIL import Image, ImageFilter

    if not broll:
        try:
            from faster_whisper import WhisperModel
            from rembg import new_session, remove
        except ImportError as exc:
            raise RuntimeError(
                "ML extras (faster-whisper, rembg) are required for speech/matte mode; "
                "install `pip install 'eyecanndy-studio[ml]'` or pass --broll for B-roll footage."
            ) from exc

        from eyecanndy.autoedit import screen_asr

    out.mkdir(parents=True, exist_ok=True)
    transfer_probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=color_transfer", "-of", "csv=p=0", str(inp)],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip().splitlines()
    hdr_transfer = next((t for t in transfer_probe if t in ("smpte2084", "arib-std-b67")), None)
    w, h = map(int, size.split("x"))
    vf = (f"crop={crop}," if crop else "") + f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={fps}"
    vargs = ["-filter_complex", fc + f";[v]fps={fps}[vo]", "-map", "[vo]", "-map", "0:a"] if fc else ["-vf", vf]
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y", "-ss", str(start), "-to", str(end), "-i", inp, *vargs,
            "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
            str(out / "base.mp4"),
        ],
        check=True,
    )
    receipt: dict = {"size": [w, h], "fps": fps, "mode": "broll" if broll else "speaker"}
    if hdr_transfer:
        receipt["hdr_input"] = hdr_transfer
        receipt["warnings"] = [
            f"HDR input ({hdr_transfer}) decoded to 8-bit SDR PNG frames without tonemapping; SDR flash_screen results reflect SDR conversion"
        ]

    cfg = station.load()
    if broll:
        (out / "words.json").write_text("[]", encoding="utf-8")
        receipt["asr"] = {"skipped": True, "reason": "broll", "words": 0, "warnings": []}
    else:
        t0 = time.time()
        if cfg["whisper"]["device"] == "cuda" or cfg["matte"]["providers"][0] != "CPUExecutionProvider":
            station.cuda_preload()
        whisper = whisper or cfg["whisper"]["model"]
        model = WhisperModel(whisper, device=cfg["whisper"]["device"], compute_type=cfg["whisper"]["compute_type"])
        pcm = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(out / "base.mp4"), "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
            capture_output=True,
            check=True,
        ).stdout
        segs, info = model.transcribe(
            np.frombuffer(pcm, dtype=np.float32).copy(),
            word_timestamps=True,
            language=language,
            vad_filter=False,
        )
        words = [
            {"w": x.word.strip(), "t0": round(x.start, 3), "t1": round(x.end, 3), "p": round(x.probability, 3)}
            for s in segs
            for x in s.words
        ]
        words, asr_warnings = screen_asr(words, pcm)
        (out / "words.json").write_text(json.dumps(words, indent=1), encoding="utf-8")
        receipt["asr"] = {
            "model": whisper,
            "language": info.language,
            "language_probability": round(info.language_probability, 3),
            "words": len(words),
            "seconds": round(time.time() - t0, 1),
            "note": "draft timings; review proper nouns before delivery",
            "warnings": asr_warnings,
        }

    frames, mattes = out / "frames", out / "matte"
    frames.mkdir(exist_ok=True)
    mattes.mkdir(exist_ok=True)
    for old in [*frames.glob("*.png"), *mattes.glob("*.png")]:
        old.unlink()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(out / "base.mp4"), str(frames / "%05d.png")], check=True)
    receipt["faces"] = {"measured": False, "reason": "skipped in broll mode"} if broll else faces.measure(out)
    files = sorted(frames.glob("*.png"))
    if broll:
        blank_matte = Image.new("L", (w, h), 0)
        for f in files:
            blank_matte.save(mattes / f.name)
        receipt["matte"] = {"mode": "broll_empty", "frames": len(files)}
    else:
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
    (out / "prep_receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    return receipt


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("inp")
    ap.add_argument("out", type=Path)
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float, required=True)
    ap.add_argument("--size", default="1080x1350")
    ap.add_argument("--crop")
    ap.add_argument("--fc", help="ffmpeg filter_complex ending in [v]")
    ap.add_argument("--whisper", default=None)
    ap.add_argument("--matte", default=None)
    ap.add_argument("--fps", type=float, default=30)
    ap.add_argument("--language", default=None)
    ap.add_argument("--broll", action="store_true", help="skip Whisper and person matte segmentation")
    a = ap.parse_args(argv)
    print(
        json.dumps(
            prep(a.inp, a.out, a.start, a.end, a.size, a.crop, a.fc, a.whisper, a.matte, a.language, a.fps, broll=a.broll)
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
