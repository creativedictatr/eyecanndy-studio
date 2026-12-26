"""Automatic edit pipeline: raw clip -> cut -> prep -> plan -> stills/build -> repair -> receipt."""

from __future__ import annotations

import argparse
import hashlib
import html
import itertools
import json
import math
import os
import re
import shlex
import shutil
import tempfile
from collections.abc import Iterable
from pathlib import Path

from PIL import Image, ImageDraw

from eyecanndy import (
    atlas_bridge,
    autocut,
    autoplan,
    core,
    faces,
    interchange,
    media,
    music,
    opportunities,
    preflight,
    review,
    station,
    still,
    subtitles,
)
from eyecanndy.build import _check_approval, build
from eyecanndy.errors import UserError

HERE = Path(__file__).resolve().parent
MIN_SIDE = 128
MIN_EDIT_S = 0.4
SOURCE_KEY = "source_key.json"
PREP_VERSION = 1  # raise this when prep, or the encodes before it, put something else into work/
OWN_FILES = re.compile(r"(raw_window|cut|out_r\d+|out_final)\.mp4")
# Everything an edit writes over or cleans up in its folder. A folder that holds one of these without MADE_HERE is not ours.
RESULTS = re.compile(
    r"(raw_window|cut|out_r\d+|out_final)\.mp4|cut\.(edl|fcpxml|otio)|(raw_words|cut_plan|plan_r\d+|receipt_r\d+|autoedit_receipt|stills_approval|opportunities)\.json"
    r"|captions\.(srt|vtt)|approval\.html|stills_sheet\.png|yon_resolved\.md|work|stills"
)
MADE_HERE = "work/made_by_eyecanndy.json"
VERIFIED = ("OFFLINE_VERIFIED", "OFFLINE_VERIFIED_WITH_SKIPS")
SOUND_IN_PLACE = "aresample=async=1:first_pts=0"  # sound that starts later than the picture gets silence in front


def _sha(p: Path) -> str:
    with p.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def parse_size(raw: str) -> tuple[int, int]:
    """The one reader of `--size`. H.264 for phones needs even sides."""
    m = re.fullmatch(r"\s*(\d+)\s*[xX]\s*(\d+)\s*", str(raw))
    if not m:
        raise UserError(f"size must be WIDTHxHEIGHT, for example 1080x1920, got {raw!r}")
    w, h = int(m[1]), int(m[2])
    if min(w, h) < MIN_SIDE or w % 2 or h % 2:
        raise UserError(f"both sides of the size must be even numbers and at least {MIN_SIDE}, got {raw!r}")
    return w, h


def default_size(fmt: str) -> tuple[int, int]:
    w, h = autoplan.FORMATS[fmt].get("default_size") or (1080, 1920)
    return w, h


def read_brief(path: Path) -> str:
    """The text of a brief (`yon.md`, `listing.md`), with a line end so that nothing takes it for a file name."""
    try:
        return path.read_text(encoding="utf-8-sig") + "\n"
    except FileNotFoundError:
        raise UserError(f"direction file not found: {path}") from None
    except UnicodeDecodeError:
        raise UserError(f"the direction file is not saved as UTF-8 text: {path}. Save it again as UTF-8 in your editor.") from None
    except OSError as exc:
        raise UserError(f"the direction file cannot be read: {path} ({exc.strerror})") from exc


def unread_lines(direction: dict) -> list[str]:
    lines = direction.get("unread") or []
    if not lines:
        return []
    shown = "; ".join(lines[:5]) + (f"; and {len(lines) - 5} more" if len(lines) > 5 else "")
    return [f"These lines of the brief were not understood and have no effect: {shown}. Check the word before the colon and the value after it."]


def _read_object(path: Path, what: str) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise UserError(f"{what} not found: {path}") from None
    except (OSError, ValueError) as exc:
        raise UserError(f"{what} is not a readable JSON file: {path} ({exc})") from exc
    if not isinstance(data, dict):
        raise UserError(f"{what} must hold one JSON object: {path}")
    return data


def picture_filter(info: media.VideoInfo) -> str:
    """Filters that turn any clip into what a player shows of it: BT.709, square pixels, even sides."""
    w, h = info.width // 2 * 2, info.height // 2 * 2
    hdr = media.sdr_filter(info)
    if hdr:
        return f"{hdr},scale={w}:{h}:{core.EXACT_COLOURS},setsar=1"
    return f"scale={w}:{h}:in_color_matrix={info.matrix}:out_color_matrix=bt709:out_range=tv:{core.EXACT_COLOURS},setsar=1,format=yuv420p"


def hdr_warning(info: media.VideoInfo) -> list[str]:
    if not info.hdr:
        return []
    return [f"{info.path.name} is an HDR recording ({info.hdr}). Its colours were converted to normal video. Compare them with the original before you publish."]


def _seek(start: float, end: float | None) -> list[str]:
    return ["-ss", f"{start:.3f}"] + (["-to", f"{end:.3f}"] if end is not None else [])


def pcm16k(src: Path, start: float = 0.0, end: float | None = None) -> bytes:
    """The sound of a clip for speech recognition."""
    with tempfile.TemporaryDirectory(prefix="eyecanndy_speech_") as tmp:
        raw = Path(tmp) / "speech.raw"
        media.run_ok(
            ["ffmpeg", "-v", "error", *_seek(start, end), "-i", media.arg(src), "-map", "0:a:0", "-af", SOUND_IN_PLACE, "-f", "f32le", "-ac", "1", "-ar", "16000", raw],
            f"Reading the sound of {src.name}",
        )
        return raw.read_bytes()


class Transcript(list):
    """Words, with the speech model that heard them and the language it heard."""

    def __init__(self, words: Iterable[dict] = (), model: str | None = None, language: str | None = None) -> None:
        super().__init__(words)
        self.model, self.language = model, language


def _speech_model(asked: str | None, usual: str, language: str | None) -> str:
    """Models whose name ends in .en know only English."""
    model = asked or usual
    if not model.endswith(".en") or language in (None, "en"):
        return model
    general = model.removesuffix(".en").removeprefix("distil-")
    if asked:
        raise UserError(f"the speech model {model} knows only English. For --language {language} use --whisper {general}")
    return general


def transcribe(src: Path, model_name: str | None = None, pcm: bytes | None = None, language: str | None = None) -> Transcript:
    preflight.require_ml()
    import numpy as np
    from faster_whisper import WhisperModel

    cfg = station.load()["whisper"]
    model = _speech_model(model_name, cfg["model"], language)
    pcm = pcm if pcm is not None else pcm16k(src)
    if cfg["device"] == "cuda":
        station.cuda_preload()
    try:
        segs, info = WhisperModel(model, device=cfg["device"], compute_type=cfg["compute_type"]).transcribe(
            np.frombuffer(pcm, dtype=np.float32), word_timestamps=True, language=language
        )
        words = [{"w": w.word.strip(), "t0": round(w.start, 3), "t1": round(w.end, 3)} for s in segs for w in (s.words or [])]
    except (OSError, RuntimeError, ValueError) as exc:
        hint = ". The first use of a speech model downloads it, which needs the network" if isinstance(exc, OSError) else ""
        raise UserError(f"speech recognition with the model {model} failed: {media.first_error(str(exc))}{hint}") from exc
    return Transcript(tidy_words(words), model=model, language=info.language)


_GLUED = re.compile(r"^(,\d{3}|[-.][A-Za-z0-9]|%[.,!?;:]*$|['’][^\W\d_]+[.,!?;:]*$)")


def tidy_words(words: list[dict]) -> list[dict]:
    out: list[dict] = []
    for w in words:
        if out and _GLUED.match(w["w"]) and not re.search(r"[.,!?;:]$", out[-1]["w"]):
            out[-1] = {"w": out[-1]["w"] + w["w"], "t0": out[-1]["t0"], "t1": w["t1"]}
        else:
            out.append(dict(w))
    if autoplan.is_turkish(out):
        out = _tr_thousands(_tr_scale_range(_tr_decimal_dot(_tr_spoken_decimal(_tr_digit_groups(_tr_number_dot(out))))))
    return out


_ASR_CREDIT = re.compile(
    r"(alt ?yazi:? ?(m\.? ?k\.?|(\S+ ){1,2}ekibi)|subtitles? by (the )?amara\.org( community)?"
    r"|transcription outsourcing,? llc"
    r"|izledi[gğ]iniz i[cç]in te[sş]ekk[uü]rler([.,!]? abone olmay[iı] unutmay[iı]n)?)[.,!?;:]*"
)
_ASR_SIGN_OFF = re.compile(r"izledi[gğ]iniz i[cç]in te[sş]ekk[uü]rler.*")
_NUMBER_WORD = re.compile(r"\d+([.,+]\d+)*(st|nd|rd|th|s|k|d|g|p|x|m|m2|m²|m3|km|cm|mm|kg)?(['’][^\W\d_]+)?", re.IGNORECASE)
NO_VOICE_DBFS = -45.0
SENTENCE_PAUSE_S = 2.0
_TR_ORDINAL = re.compile(
    r"((kat|sıra|gün|yıl|hafta|sınıf|derece|bölüm|madde|el)"
    r"(ı|i|u|ü|sı|si|su|sü)?(n?(da|de|ta|te|dan|den|tan|ten|a|e|ı|i|ın|in|un|ün))?"
    r"|(sıra|hafta|derece|madde)y(a|e|ı|i))(ki)?[.,!?;:]*"
)
_TR_SCALE = {"bin": 3, "milyon": 6}
_TR_LABEL = ("daire", "blok", "oda", "kapi", "kat", "no", "numara", "parsel", "ada", "pafta", "villa")
_TR_DETERMINER = ("bu", "şu", "o", "bir", "her", "hangi")
_TR_CURRENCY = re.compile(r"(lira|tl|dolar|euro|avro|₺|\$|€)\w*")
_TR_LINK = ("ile", "ila", "veya", "-")


def _in_sentence(words: list[dict], i: int, j: int) -> bool:
    before = i > 0 and words[i]["t0"] - words[i - 1]["t1"] < SENTENCE_PAUSE_S and not re.search(r"[.!?]$", words[i - 1]["w"]) and words[i]["w"][:1].islower()
    after = j < len(words) and words[j]["t0"] - words[j - 1]["t1"] < SENTENCE_PAUSE_S and words[j]["w"][:1].islower()
    return bool(before or after)


def screen_asr(words: list[dict], pcm: bytes | None = None, sr: int = 16000) -> tuple[list[dict], list[str]]:
    kept: list[dict] = []
    warnings: list[str] = []
    x = None
    if pcm is not None:
        import numpy as np

        x = np.frombuffer(pcm, dtype=np.float32)

    def dbfs(w: dict) -> float:
        seg = x[int(w["t0"] * sr) : max(int(w["t1"] * sr), int(w["t0"] * sr) + 1)]
        return 20 * np.log10(float(np.sqrt(np.mean(seg.astype(np.float64) ** 2))) + 1e-12) if seg.size else -120.0

    i = 0
    while i < len(words):
        n = next(
            (n for n in (6, 5, 4, 3, 2, 1) if i + n <= len(words) and _ASR_CREDIT.fullmatch(core.fold_key(" ".join(w["w"] for w in words[i : i + n])))),
            0,
        )
        if not n:
            kept.append(words[i])
            i += 1
            continue
        said, t0 = " ".join(w["w"] for w in words[i : i + n]), words[i]["t0"]
        loud = None if x is None else max(dbfs(w) for w in words[i : i + n])
        if loud is not None and loud < NO_VOICE_DBFS:
            warnings.append(f"ASR credit dropped: {said!r} at {t0} s ({loud:.0f} dBFS)")
        elif _in_sentence(words, i, i + n):
            warnings.append(f"credit-like words kept: {said!r} at {t0} s inside sentence")
            kept.extend(words[i : i + n])
        elif _ASR_SIGN_OFF.fullmatch(core.fold_key(said)):
            warnings.append(f"sign-off kept: {said!r} at {t0} s; verify by ear")
            kept.extend(words[i : i + n])
        else:
            warnings.append(f"ASR credit dropped: {said!r} at {t0} s")
        i += n
    for w in kept:
        if x is not None and (db := dbfs(w)) < NO_VOICE_DBFS:
            warnings.append(f"no voice under {w['w']!r} at {w['t0']} s ({db:.0f} dBFS)")
        token = w["w"].strip(".,!?;:\"()")
        if re.search(r"[^\W\d_]", token) and re.search(r"\d", token) and not _NUMBER_WORD.fullmatch(token):
            warnings.append(f"mixed letters/digits in {w['w']!r} at {w['t0']} s")
    return kept, warnings


def _tr_number_dot(words: list[dict]) -> list[dict]:
    out = [dict(w) for w in words]
    for a, b in itertools.pairwise(out):
        if re.fullmatch(r"\d+\.", a["w"]) and b["w"][:1].islower():
            if _TR_ORDINAL.fullmatch(b["w"]):
                a["shown"] = a["w"]
            a["w"] = a["w"][:-1]
    return out


def _bare_word(w: dict | None) -> str:
    return core.fold_key(re.sub(r"[.,!?;:]+$", "", w["w"])) if w else ""


def _labelled(words: list[dict], i: int) -> bool:
    before = _bare_word(words[i - 1]) if i > 0 else ""
    plural = re.fullmatch(r"(\w+?)(lar|ler)i?", before)
    return (before in _TR_LABEL or bool(plural and plural.group(1) in _TR_LABEL)) and not (
        i > 1 and _bare_word(words[i - 2]) in _TR_DETERMINER
    )


def _unsure(w: dict) -> dict:
    return {**w, "unsure": True}


def _tr_digit_groups(words: list[dict]) -> list[dict]:
    out: list[dict] = []
    i = 0
    while i < len(words):
        j = i + 1
        if re.fullmatch(r"\d{1,3}", words[i]["w"]):
            while j < len(words) and re.fullmatch(r"\d{3}[.,!?;:]*", words[j]["w"]):
                j += 1
                if not words[j - 1]["w"].isdigit():
                    break
        if j - i < 2:
            out.append(words[i])
            i += 1
            continue
        groups = [w["w"] for w in words[i:j]]
        after = _bare_word(words[j] if j < len(words) else None)
        two = j + 1 < len(words) and bool(re.fullmatch(r"\d{2}", after)) and bool(re.fullmatch(r"\d{2}[.,!?;:]*", words[j + 1]["w"]))
        phone = groups[0].startswith("0") or (groups[-1].isdigit() and two)
        if i > 0 and words[i - 1]["w"].isdigit():
            out[-1], phone = _unsure(out[-1]), True
        while phone and words[j - 1]["w"].isdigit() and j < len(words) and re.fullmatch(r"\d{2}[.,!?;:]*", words[j]["w"]):
            j += 1
        if phone:
            out.extend(_unsure(w) for w in words[i:j])
        elif (groups[-1].startswith("000") or _TR_CURRENCY.fullmatch(after)) and not _labelled(words, i):
            out.append({"w": ".".join(groups), "t0": words[i]["t0"], "t1": words[j - 1]["t1"]})
        else:
            out.extend(_unsure(w) for w in words[i:j])
        i = j
    return out


def _tr_spoken_decimal(words: list[dict]) -> list[dict]:
    out: list[dict] = []
    i = 0
    while i < len(words):
        if i + 2 < len(words) and re.fullmatch(r"\d+", words[i]["w"]) and words[i + 1]["w"].lower() == "virgül" and re.fullmatch(r"\d+[.,!?;:]*", words[i + 2]["w"]):
            j, frac = i + 3, words[i + 2]["w"]
            more = re.fullmatch(r"\d", frac) and j < len(words) and re.fullmatch(r"\d{1,2}", words[j]["w"])
            if more and j + 1 < len(words) and re.fullmatch(r"(bin|milyon)[.,!?;:]*", words[j + 1]["w"]):
                frac, j = frac + words[j]["w"], j + 1
            elif more:
                out.extend([_unsure(words[i]), words[i + 1], _unsure(words[i + 2]), _unsure(words[j])])
                i = j + 1
                continue
            out.append({"w": f"{words[i]['w']},{frac}", "t0": words[i]["t0"], "t1": words[j - 1]["t1"]})
            i = j
        else:
            out.append(words[i])
            i += 1
    return out


def _scaled(said: str, scale: str) -> str | None:
    n = re.fullmatch(r"(\d{1,3})(?:,(\d+))?", said)
    zeros = _TR_SCALE[scale]
    if not n or len(n.group(2) or "") > zeros:
        return None
    frac = n.group(2) or ""
    return f"{int(n.group(1) + frac + '0' * (zeros - len(frac))):,}".replace(",", ".")


def _tr_decimal_dot(words: list[dict]) -> list[dict]:
    out = [dict(w) for w in words]
    for k, w in enumerate(out):
        m = re.fullmatch(r"(%?)(\d+)\.(\d{1,2})(%?)([.,!?;:]*)", w["w"])
        if not m:
            continue
        before, after = _bare_word(out[k - 1] if k else None), _bare_word(out[k + 1] if k + 1 < len(out) else None)
        rate = m.group(2) == "0" and before.startswith(("faiz", "oran"))
        ranged = after in _TR_LINK and k + 3 < len(out) and re.fullmatch(r"\d+([.,]\d{1,2})?", out[k + 2]["w"]) and _bare_word(out[k + 3]) in _TR_SCALE
        if rate or m.group(1) or m.group(4) or before == "yüzde" or after in _TR_SCALE or ranged:
            w["w"] = f"{m.group(1)}{m.group(2)},{m.group(3)}{m.group(4)}{m.group(5)}"
    return out


def _tr_scale_range(words: list[dict]) -> list[dict]:
    out = [dict(w) for w in words]
    for k in range(len(out) - 3):
        scale = re.sub(r"[.,!?;:]+$", "", out[k + 3]["w"])
        if out[k + 1]["w"].lower() in _TR_LINK and scale in _TR_SCALE and re.fullmatch(r"\d{1,3}(,\d+)?", out[k + 2]["w"]) and (full := _scaled(out[k]["w"], scale)):
            high = _scaled(out[k + 2]["w"], scale)
            if _labelled(out, k) or (high and int(full.replace(".", "")) > int(high.replace(".", ""))):
                out[k], out[k + 2] = _unsure(out[k]), _unsure(out[k + 2])
            else:
                out[k]["w"] = full
    return out


def _tr_thousands(words: list[dict]) -> list[dict]:
    out: list[dict] = []
    for w in words:
        m = re.fullmatch(r"(bin|milyon)([.,!?;:]*)", w["w"])
        number = _scaled(out[-1]["w"], m.group(1)) if out and m else None
        if number:
            out[-1] = {**out[-1], "w": number + m.group(2), "t1": w["t1"]}
        else:
            out.append(w)
    return out


def plan_words(cut: dict) -> list[dict]:
    return [{"w": w["w"], "t0": w["t0"], "t1": w["t1"]} for w in cut["words"]]


def build_contact_sheet(images: list[Path], out_path: Path, thumb_w: int = 360, per_row: int = 4) -> Path:
    """Arrange key stills in rows on one contact sheet PNG."""
    ims = [Image.open(p).convert("RGB") for p in images]
    if not ims:
        raise ValueError("no images for contact sheet")
    ratio = ims[0].height / ims[0].width
    thumb_h = max(120, round(thumb_w * ratio))
    pad = 16
    cols, rows = min(per_row, len(ims)), math.ceil(len(ims) / per_row)
    sheet = Image.new("RGB", (cols * (thumb_w + pad) + pad, rows * (thumb_h + pad) + pad), (14, 17, 24))
    draw = ImageDraw.Draw(sheet)
    for k, im in enumerate(ims):
        x0, y0 = pad + k % per_row * (thumb_w + pad), pad + k // per_row * (thumb_h + pad)
        sheet.paste(im.resize((thumb_w, thumb_h), Image.LANCZOS), (x0, y0))
        draw.rectangle([x0, y0, x0 + thumb_w - 1, y0 + thumb_h - 1], outline=(56, 189, 248), width=2)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)
    return out_path


RESERVED_STILLS_FILES = {"plan_r0.json", "stills_approval.json", "stills_sheet.png", "approval.html"}


def _snapshot_direction(direction_path: Path | None, out: Path) -> tuple[str | None, str | None]:
    """Snapshot an external --yon direction file inside out without colliding with stills artifacts."""
    if not direction_path or not direction_path.is_file():
        return None, None
    snap_name = direction_path.name if direction_path.name not in RESERVED_STILLS_FILES else "yon_direction.md"
    yon_snapshot = out / snap_name
    if yon_snapshot.is_symlink():
        yon_snapshot.unlink()
    if direction_path.resolve() != yon_snapshot.resolve():
        shutil.copy2(direction_path, yon_snapshot)
    return yon_snapshot.name, _sha(yon_snapshot)


def write_stills_approval(out: Path, sheet_path: Path, still_paths: list[Path], plan_path: Path, fmt: str, *, allow_silent: bool = False) -> Path:
    """Generate offline HTML approval page for key stills prior to full MP4 render."""
    cards = "\n".join(
        f'<div class="card"><img src="{html.escape(p.relative_to(out).as_posix(), quote=True)}"><div class="lbl">{html.escape(p.name, quote=True)}</div></div>'
        for p in still_paths
    )
    out_title = html.escape(out.name, quote=True)
    fmt_esc = html.escape(fmt, quote=True)
    plan_name = html.escape(plan_path.name, quote=True)
    sheet_rel = html.escape(sheet_path.relative_to(out).as_posix(), quote=True)
    command = ["eyecanndy", "build", str(out / "work"), str(plan_path), str(out / "out_final.mp4")] + (["--allow-silent"] if allow_silent else [])
    cmd_text = html.escape(shlex.join(command), quote=True)
    html_text = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'self' data:; style-src 'self' 'unsafe-inline'; img-src 'self' data: file:;">
<title>Stills Approval: {out_title}</title>
<style>
body{{margin:0;background:#0c0f16;color:#f1f5f9;font:15px/1.5 system-ui,sans-serif;padding:24px}}
h1{{margin:0 0 8px;font-size:22px}} .meta{{color:#94a3b8;margin-bottom:18px}}
.sheet img{{max-width:100%;border-radius:12px;border:1px solid #2b3548;margin-bottom:20px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:16px}}
.card{{background:#141923;border:1px solid #253044;border-radius:12px;padding:10px}}
.card img{{width:100%;border-radius:8px;display:block}} .lbl{{margin-top:8px;font-size:13px;color:#38bdf8}}
pre{{background:#090b10;border:1px solid #253044;border-radius:10px;padding:14px;overflow:auto;font-size:13px}}
</style></head><body>
<h1>Eyecanndy Studio — Key Stills Approval ({fmt_esc})</h1>
<div class="meta">Plan: {plan_name} · Review composition, safe zones, and face clearance before setting status="approved" in stills_approval.json and encoding full MP4.</div>
<div class="sheet"><img src="{sheet_rel}" alt="contact sheet"></div>
<div class="grid">{cards}</div>
<h2>Approve &amp; Render Full Video</h2>
<pre>{cmd_text}</pre>
</body></html>"""
    target = out / "approval.html"
    target.write_text(html_text, encoding="utf-8")
    return target


def _default_person(w: int, h: int) -> dict:
    return {
        "head_top": round(0.18 * h),
        "bottom": round(0.95 * h),
        "cx": round(0.5 * w),
        "face_rows": [round(0.20 * h), round(0.42 * h)],
        "probe": round(0.28 * h),
    }


def still_times(plan: dict) -> list[float]:
    """Moments to look at before the full render.

    12, 40 and 72 % of the edit give the overview. A kind of graphic that is not complete in one of
    these pictures gets its own: the last frame before it leaves, when all of its text has arrived.
    """
    fps, duration = plan["fps"], float(plan["duration"])
    last_frame = max(0, round(duration * fps) - 1)

    def frame(t: float) -> int:
        return min(last_frame, max(0, math.floor(t * fps + 1e-6)))

    def complete(e: dict) -> tuple[int, int]:
        """First and last frame that show the whole graphic. The numbers are the timing of comp.html."""
        life = e["t_out"] - e["t_in"]
        rows = [r for key in ("words", "lines", "items", "messages") for r in e.get(key) or [] if isinstance(r, dict)]
        arrived = [t + 0.2 for r in rows if isinstance(t := r.get("t0", r.get("t")), (int, float))]
        settled = e["t_in"] + (0.72 * life if e["type"] in ("ad_widget", "text3d") else 0.6)
        last = frame(max(e["t_out"] - e.get("dur_out", 0.28), e["t_in"] + life / 2))
        return min(last, frame(max([settled, *arrived])) + 1), last

    shown = {min(frame(max(0.05, duration * q)), frame(duration - 0.05)) for q in (0.12, 0.40, 0.72)}
    kinds: dict[str, list[tuple[int, int]]] = {}
    for e in plan["elements"]:
        stops = [c["t"] for c in e.get("cards") or [] if isinstance(c.get("t"), (int, float))]
        for k, t in enumerate(stops):  # a deck shows one card at a time, and every fact is looked at
            until = stops[k + 1] - 0.35 if k + 1 < len(stops) else e["t_out"] - e.get("dur_out", 0.28)
            kinds[f"{e['id']} {k}"] = [(frame(t + (0.4 if k == 0 else 0)) + 1, frame(until))]
        if not stops:
            # The type belongs to the name: "fact0" can be a headline and "fact2" the price.
            kinds.setdefault(f"{e['type']} " + re.sub(r"\d+", "", str(e.get("id"))), []).append(complete(e))
    for spans in kinds.values():
        if not any(a <= f <= b for a, b in spans for f in shown):
            shown.add(max(spans, key=lambda span: span[1] - span[0])[1])
    for f in sorted(shown):  # no two pictures of nearly the same moment, unless both are needed
        rest = shown - {f}
        if any(abs(f - g) < 0.5 * fps for g in rest) and all(any(a <= g <= b for a, b in spans for g in rest) for spans in kinds.values()):
            shown = rest
    return [f / fps for f in sorted(shown)]


def approved(out: Path) -> bool:
    """True when the pictures in this folder were approved. A full run stops here while they still wait."""
    p = out / "stills_approval.json"
    if not p.is_file():
        return False
    if _read_object(p, "stills approval").get("status") != "approved":
        raise UserError(
            f'The pictures of this edit wait for your approval. Open {out / "approval.html"}, look at them, then write "status": "approved" '
            f"in {p} and run this command again. To render without this step, use another output folder."
        )
    return True


def _approval_outdated(out: Path, why: str) -> UserError:
    return UserError(
        f"What was approved in {out} is not what this command would make: {why}. Run it with --stills-only and approve the new pictures, "
        "or use another output folder. The command in approval.html still renders what was approved."
    )


def make_folder(out: Path) -> None:
    try:
        out.mkdir(parents=True, exist_ok=True)
    except (FileExistsError, NotADirectoryError):
        raise UserError(f"cannot use the output folder {out}: a file has this name. Choose another one.") from None
    except OSError as exc:
        raise UserError(f"cannot make the output folder {out}: {exc.strerror}") from exc
    if not os.access(out, os.W_OK):
        raise UserError(f"no permission to write into the output folder {out}")


def claim_folder(out: Path, *inputs: str | Path | None, brief: Path | None = None) -> None:
    """Make the output folder. Refuse to work on one of its own results, and a folder with files of somebody else that would be lost."""
    for src in inputs:
        p = Path(src).resolve() if src else None
        if p and (p.is_relative_to(out / "work") or (p.parent == out and OWN_FILES.fullmatch(p.name))):
            raise UserError(f"{p} is a result of an earlier run and would be overwritten. Choose another output folder.")
    make_folder(out)
    mark = out / MADE_HERE
    # Folders of version 2.2 have no mark, but the frames and their record.
    if not mark.is_file() and not (out / "work" / "prep_receipt.json").is_file():
        taken = sorted(p.name for p in out.iterdir() if RESULTS.fullmatch(p.name) or (brief and p.name == brief.name and p.resolve() != brief.resolve()))
        if taken:
            more = f" and {len(taken) - 1} more" if len(taken) > 1 else ""
            raise UserError(f"{out} already holds {taken[0]}{more}, and no earlier run made it. The edit would replace it. Choose another output folder.")
    try:
        mark.parent.mkdir(exist_ok=True)
        if not mark.is_file():
            mark.write_text("{}", encoding="utf-8")
    except OSError as exc:
        raise UserError(f"cannot use the folder {out}: {exc.strerror or exc}") from exc


def _keep_corrections(out: Path) -> None:
    """Stop before words that a person corrected are written over with recognised ones."""
    heard = out / "raw_words.json"
    try:
        known = json.loads((out / MADE_HERE).read_text(encoding="utf-8")).get("raw_words")
        changed = heard.is_file() and known is not None and known != _sha(heard)
    except (OSError, ValueError, AttributeError):
        return
    if changed:
        raise UserError(f"{heard} holds corrected words, and this run would replace them. Use them with --words {shlex.quote(str(heard))}, or rename the file.")


def _write_heard(out: Path, words: list, by_hand: bool = False) -> None:
    heard = out / "raw_words.json"
    heard.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
    (out / MADE_HERE).write_text(json.dumps({"raw_words": "corrected" if by_hand else _sha(heard)}), encoding="utf-8")


def _check_window(info: media.VideoInfo, start: float, end: float | None) -> None:
    length = info.duration_s or math.inf
    if not math.isfinite(start) or start < 0:
        raise UserError(f"--start must be 0 or more seconds, got {start}")
    if end is not None and (not math.isfinite(end) or end <= start):
        raise UserError(f"--end must be later than --start ({start:g} s), got {end}")
    if start >= length:
        raise UserError(f"--start {start:g} is beyond the end of {info.path.name}, which lasts {length:.1f} s")
    if min(length, math.inf if end is None else end) - start < MIN_EDIT_S:
        raise UserError(f"less than {MIN_EDIT_S} s of {info.path.name} is left to edit")


def _known_key(work: Path) -> dict:
    try:
        return json.loads((work / SOURCE_KEY).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _prepared(work: Path, key: dict) -> bool:
    """True when the frames in work/ were made from exactly this source with these settings, and are all there."""
    frames, mattes = (len(list((work / sub).glob("*.png"))) for sub in ("frames", "matte"))
    return _known_key(work) == key and frames == mattes > 0 and (work / "words.json").is_file()


def _removed_speech(cut: dict) -> list[str]:
    gone = [f"\"{d['text']}\" at {d['t0']:.1f} s ({d['why']})" for d in cut["dropped"]]
    if not gone:
        return []
    return [f"Speech was cut out: {'; '.join(gone[:5])}{f'; and {len(gone) - 5} more' if len(gone) > 5 else ''}. Listen whether it may go; cut_plan.json lists everything."]


def run(
    raw: Path,
    out: Path,
    start: float,
    end: float | None,
    size: str | None,
    profile_path: Path,
    rounds: int,
    fmt: str | None = None,
    card: dict | None = None,
    music_src: str | None = None,
    transition: str | None = None,
    direction_path: Path | None = None,
    stills_only: bool = False,
    broll: bool = False,
    cuts_override: list[float] | None = None,
    allow_silent: bool = False,
    whisper: str | None = None,
    language: str | None = None,
    words_path: Path | None = None,
) -> dict:
    """Edit one recording. `fmt`, `transition` and `music_src` are explicit choices and win over the brief."""
    from eyecanndy.prep import prep

    # Everything that can be wrong with the request is said before the first long step.
    media.require("ffmpeg", "ffprobe")
    info = media.probe(raw)
    picture = picture_filter(info)
    _check_window(info, start, end)
    given = None
    if words_path:
        given = autocut.read_words(words_path, min(info.duration_s or math.inf, math.inf if end is None else end) - start)
        if not given:
            raise UserError(f"{words_path} has no words. For footage without speech, pass --broll.")
    if rounds < 1:
        raise UserError(f"--rounds must be at least 1, got {rounds}")
    profile = _read_object(profile_path, "profile")
    direction = atlas_bridge.parse_direction(read_brief(direction_path)) if direction_path else {}
    fmt = fmt or direction.get("format") or profile.get("format") or "story"
    if fmt not in autoplan.FORMATS:
        raise UserError(f"unknown preset {fmt!r}. Presets: {', '.join(sorted(autoplan.FORMATS))}")
    if transition and transition not in (known := {*core.TRANSITIONS, "mix", "none", "fade", "cut"}):
        raise UserError(f"unknown transition {transition!r}. Transitions: {', '.join(sorted(known))}")
    w, h = parse_size(size) if size else default_size(fmt)
    size = f"{w}x{h}"
    if music_src is None and direction_path:
        track = music.measure(music.resolve(direction.get("music"), direction_path.resolve().parent, Path.cwd()))
    else:
        track = music.measure(music.resolve(music_src))
    if not broll and not info.has_audio:
        raise UserError(f"{raw.name} has no sound, and this edit follows the speech. For footage without speech, pass --broll.")
    preflight.require_renderer()
    out = out.resolve()
    by_approval = not stills_only and approved(out)
    claim_folder(out, raw, track and track["src"], brief=direction_path)
    if not given:
        _keep_corrections(out)

    work = out / "work"
    source = {"file": raw.name, "sha256": _sha(raw), "window": [start, end]}
    key = {"version": PREP_VERSION, "source_sha256": source["sha256"], "window": [start, end], "size": [w, h], "mode": "broll" if broll else "speech"}
    if not broll:
        key["matte"] = {k: station.load()["matte"].get(k) for k in ("model", "size")}
    if by_approval and {k: _known_key(work).get(k) for k in key} != key:
        raise _approval_outdated(out, "the clip, its start and end, or the size is another one")

    warnings = hdr_warning(info) + unread_lines(direction) + music.quiet_warning(track)
    if card:
        profile["person_card"] = card

    speech: dict | None = None
    if given:
        words = given
        speech = {"words_from": words_path.name, "language": language, "words": len(words)}
        _write_heard(out, words, by_hand=words_path.resolve() == out / "raw_words.json")
    elif not broll:
        pcm = pcm16k(raw, start, end)
        raw_words = transcribe(raw, whisper, pcm, **({"language": language} if language else {}))
        speech = {"model": getattr(raw_words, "model", None) or whisper, "language": getattr(raw_words, "language", None) or language, "words": len(raw_words)}
        if not whisper and str(speech["model"]).endswith(".en"):
            warnings.append(f"The speech was read with {speech['model']}, a model that knows only English. For another language pass it, for example --language tr.")
        _write_heard(out, raw_words)
        words, asr_warnings = screen_asr(raw_words, pcm)
        warnings += asr_warnings
        if not words:
            raise UserError(f"no speech was heard in {raw.name}. For footage without speech, pass --broll.")

    window = out / "raw_window.mp4"
    sound: list[str] = []
    if info.has_audio:
        # The usual AAC mode of FFmpeg 9.1 never finishes on some recordings; "fast" is made for bit rates like this one.
        sound = ["-map", "0:a:0", "-af", SOUND_IN_PLACE, *media.AAC] + (["-ac", "2"] if info.audio[0].channels > 2 else [])
    media.run_ok(
        [
            "ffmpeg", "-v", "error", "-y", *_seek(start, end), "-i", media.arg(raw), "-map", "0:V:0", *sound,
            "-map_metadata", "-1",  # a phone writes the place of recording into the file
            # start_time=0 holds the first picture when it starts later than the sound; from version 8 FFmpeg does not do so by itself.
            "-vf", f"{picture},fps={info.rate_arg}:start_time=0,{media.BT709}", "-c:v", "libx264", "-crf", "14", "-preset", "medium", *media.H264_COMPAT, window,
        ],
        f"Reading {raw.name}",
    )
    shot = media.probe(window)
    duration, fps = shot.duration_s or 0.0, shot.fps
    if broll:
        _write_heard(out, [])
        cut = {
            "keep": [[0.0, round(duration, 4)]],
            "words": [],
            "dropped": [],
            "duration": round(duration, 4),
            "profile": profile.get("cut") or {},
        }
    else:
        cut = autocut.cut_plan(words, duration, profile.get("cut"), fps)
        warnings += _removed_speech(cut)
    key.update(rate=shot.rate_arg, keep=cut["keep"])
    reuse = _prepared(work, key)
    if by_approval and not reuse:
        raise _approval_outdated(out, "the speech was cut differently this time")
    (out / "cut_plan.json").write_text(json.dumps(cut, indent=1, ensure_ascii=False), encoding="utf-8")
    if not cut["keep"]:
        raise UserError(f"nothing of {raw.name} is left after the cut. {' '.join(_removed_speech(cut))}")
    for old in ("cut.edl", "cut.fcpxml", "cut.otio"):
        (out / old).unlink(missing_ok=True)
    handoff = [p.name for p in interchange.write_all(cut, fps, window, w, h, duration, out)]
    if not reuse:
        for old in (SOURCE_KEY, "faces.json"):
            (work / old).unlink(missing_ok=True)
        autocut.render_cut(window, cut["keep"], out / "cut.mp4", fps)
        prep_args = [str(out / "cut.mp4"), work, 0.0, cut["duration"], size, None, None]
        if broll:
            prep(*prep_args, fps=fps, broll=True)
        else:
            prep(*prep_args, fps=fps, words=plan_words(cut))
    cut_words = plan_words(cut)
    mattes = sorted((work / "matte").glob("*.png"))
    if not mattes:
        raise UserError(f"no picture could be read from {raw.name}")
    try:
        warnings += json.loads((work / "prep_receipt.json").read_text(encoding="utf-8")).get("warnings") or []
    except (OSError, ValueError):
        pass
    person = _default_person(w, h) if broll else autoplan.person_box(mattes[:: max(1, len(mattes) // 30)])
    seg = [b - a for a, b in cut["keep"]]
    if cuts_override:
        cuts = sorted({round(float(c), 4) for c in cuts_override if 0.05 < float(c) < cut["duration"] - 0.05})
    else:
        cuts = [round(sum(seg[:k]), 4) for k in range(1, len(seg))]
    face_note, boxes = (
        ({"measured": False, "reason": "skipped in broll mode"}, None)
        if broll
        else face_boxes(work, len(mattes))
    )
    plan = autoplan.make_plan(cut_words, len(mattes), fps, (w, h), person, profile, cuts, boxes, direction=direction, explicit={"format": fmt, "transition": transition})
    if track:
        plan["music"] = music.plan_music(track["src"], cuts, plan["duration"])
        without = plan["duration"] - track.get("seconds", math.inf)
        if without > 0.25:
            warnings.append(f"The music track {Path(track['src']).name} is shorter than the video. The last {without:.1f} s have no music. Choose a longer track.")
    warnings += plan.get("warnings") or []
    if cut_words and not plan["elements"]:  # without words the planner has said why
        warnings.append(f"No graphics were planned, so the video shows none. The preset {fmt} takes its text from what is said, and found nothing to show here.")

    plan_path = out / "plan_r0.json"
    plan_text = json.dumps(plan, indent=1, ensure_ascii=False)
    if by_approval and (why := _check_approval(out / "stills_approval.json", hashlib.sha256(plan_text.encode("utf-8")).hexdigest())):
        raise _approval_outdated(out, why)
    (work / "words.json").write_text(json.dumps(cut_words, ensure_ascii=False), encoding="utf-8")
    subtitles.write(cut_words, out)
    (work / SOURCE_KEY).write_text(json.dumps(key, indent=1), encoding="utf-8")
    plan_path.write_text(plan_text, encoding="utf-8")
    made = {
        "source": source,
        "profile": {"path": str(profile_path), "version": profile.get("version"), "format": fmt},
        "handoff": handoff,
        "prep_reused": reuse,
        **({"speech": speech} if speech else {}),
        **({"music": track} if track else {}),
    }

    if stills_only:
        for old in (out / "stills").glob("still_*.png"):
            old.unlink()
        rendered = still.still_batch(work, plan_path, still_times(plan), out / "stills", notes=warnings)
        sheet = build_contact_sheet(rendered, out / "stills_sheet.png")
        approval = write_stills_approval(out, sheet, rendered, plan_path, fmt, allow_silent=allow_silent)
        approval_json = out / "stills_approval.json"
        yon_name, yon_sha = _snapshot_direction(direction_path, out)
        approval_payload = {
            "schema": "eyecanndy-stills-approval.v1",
            "status": "pending",
            "format": fmt,
            "size": size,
            "plan": plan_path.name,
            "plan_sha256": _sha(plan_path),
            "yon": yon_name,
            "yon_sha256": yon_sha,
            "stills_sheet": sheet.name,
            "stills_sheet_sha256": _sha(sheet),
            "source_file": raw.name,
            "source_sha256": source["sha256"],
        }
        approval_json.write_text(json.dumps(approval_payload, indent=2, ensure_ascii=False), encoding="utf-8")
        rec_stills = {
            **made,
            "status": "STILLS_READY",
            "plan": str(plan_path),
            "stills": [str(p) for p in rendered],
            "stills_sheet": str(sheet),
            "approval_html": str(approval),
            "stills_approval": str(approval_json),
            "warnings": list(dict.fromkeys(warnings)),
        }
        _write_receipt(out, rec_stills)
        return rec_stills

    history = []
    rec: dict = {}
    # An approved plan is built as it is. A repaired one would need a new approval.
    for r in range(1 if by_approval else rounds):
        plan_path, video = out / f"plan_r{r}.json", out / f"out_r{r}.mp4"
        plan_path.write_text(json.dumps(plan, indent=1, ensure_ascii=False), encoding="utf-8")
        video.unlink(missing_ok=True)
        rec = build(work, plan_path, video, allow_silent=allow_silent)
        (out / f"receipt_r{r}.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
        failing = [k for k, v in rec["gates"].items() if v not in ("PASS", "SKIPPED")]
        history.append({"round": r, "status": rec["status"], "failing": failing})
        if rec["status"] in VERIFIED:
            break
        nxt = autoplan.repair(plan, rec)
        if nxt is None:
            break
        plan = nxt
    last = history[-1]["round"]
    for old in [*out.glob("plan_r*.json"), *out.glob("receipt_r*.json"), *out.glob("out_r*.mp4")]:
        if (m := re.fullmatch(r"\w+_r(\d+)", old.stem)) and int(m[1]) > last:
            old.unlink()  # a later round of an older run
    if by_approval and rec["status"] not in VERIFIED:
        warnings.append("The plan you approved did not pass the checks and was not changed on its own. Change the brief or an option and start again with --stills-only.")

    receipt = {
        **made,
        "cut": {"kept_s": cut["duration"], "segments": len(cut["keep"]), "dropped": cut["dropped"]},
        "person": person,
        "faces": face_note,
        "rounds": history,
        "status": rec.get("status"),
        **({"plan_errors": rec["plan_errors"]} if rec.get("plan_errors") else {}),
        **({"reasons": rec["reasons"]} if rec.get("reasons") else {}),
        "warnings": list(dict.fromkeys(warnings + rec.get("warnings", []))),
        "output": str(video) if video.is_file() else None,
        "output_sha256": rec.get("output_sha256"),
        "receipt": str(out / f"receipt_r{last}.json"),
        "limit": "OFFLINE_VERIFIED at most; human review required before delivery.",
    }
    _write_receipt(out, receipt)
    receipt.update(extras(out, receipt, cut_words, raw.name))
    _write_receipt(out, receipt)
    return receipt


def face_boxes(work: Path, n_frames: int) -> tuple[dict, list | None]:
    note = faces.ensure(work)
    try:
        return note, core.read_faces(work, n_frames)
    except ValueError:
        return note, None


def _write_receipt(out: Path, receipt: dict) -> None:
    (out / "autoedit_receipt.json").write_text(json.dumps(receipt, indent=1, ensure_ascii=False), encoding="utf-8")


def extras(out: Path, receipt: dict, words: list[dict], video: str) -> dict:
    res: dict = {}
    ledger = os.environ.get("EYECANNDY_OPPORTUNITIES") or os.environ.get("MOTIONKIT_OPPORTUNITIES")
    try:
        ops = opportunities.pitch(words, video, ledger)
        (out / "opportunities.json").write_text(json.dumps(ops, indent=1, ensure_ascii=False), encoding="utf-8")
        if ledger:
            opportunities.merge(ops, ledger)
        res["opportunities"] = {"pitched": len(ops), "file": "opportunities.json", "ledger": ledger}
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as e:
        res["opportunities"] = {"error": f"{type(e).__name__}: {e}", "ledger": ledger}
    if not receipt["output"]:
        return res
    try:
        res["review_page"] = review.page(out, Path(receipt["output"]).name).name
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as e:
        res["review_page"] = {"error": f"{type(e).__name__}: {e}"}
    return res


def main(argv: list[str] | None = None) -> int:
    niches = sorted(autoplan.NICHES)
    ap = argparse.ArgumentParser(prog="eyecanndy autoedit", description="Edit one recording: cut, text and graphics, sound, checks.")
    ap.add_argument("raw", type=Path, nargs="?", help="the recording")
    ap.add_argument("out", type=Path, nargs="?", help="folder for the results")
    ap.add_argument("--suggest", choices=niches, help="print the presets for a kind of work and stop")
    ap.add_argument("--niche", choices=niches, help="use the first preset for a kind of work")
    ap.add_argument("--format", choices=sorted(autoplan.FORMATS), help="preset; without it the brief decides, then --niche, then kinetic")
    ap.add_argument("--card", type=Path, help="JSON file about the speaker, for the name card")
    ap.add_argument("--music", help="'synth', 'none' or an audio file; without it the brief decides")
    ap.add_argument("--transition", choices=[*sorted(core.TRANSITIONS), "mix", "none"], help="at cuts; without it the brief decides, then the preset")
    ap.add_argument("--yon", type=Path, help="brief: a text file with lines such as 'Headline: ...' (yon.md)")
    ap.add_argument("--stills-only", action="store_true", help="make pictures and an approval page first, no video")
    ap.add_argument("--broll", action="store_true", help="footage without speech: no speech recognition, no person cut-out")
    ap.add_argument("--allow-silent", action="store_true", help="accept a video without any sound")
    ap.add_argument("--language", help="language that is spoken, for example tr or en; without it the language is detected")
    ap.add_argument("--whisper", metavar="MODEL", help="speech model, for example small or large-v3-turbo; default: your saved setting")
    ap.add_argument("--words", type=Path, metavar="FILE", help="use this word list and recognise no speech, for example OUT/raw_words.json after you corrected a word")
    ap.add_argument("--start", type=float, default=0.0, help="use the recording from this second")
    ap.add_argument("--end", type=float, help="use the recording up to this second")
    ap.add_argument("--size", help="WIDTHxHEIGHT; default: the size of the preset, 1080x1920 for most")
    ap.add_argument("--profile", type=Path, default=HERE / "styles" / "profile.json", help="JSON file with cut and caption settings")
    ap.add_argument("--rounds", type=int, default=3, help="most attempts to repair a plan that fails the checks (default 3)")
    a = ap.parse_args(argv)
    if a.suggest:
        print(json.dumps({"niche": a.suggest, "formats": autoplan.suggest(a.suggest)}))
        return 0
    if not (a.raw and a.out):
        ap.error("RAW and OUT_DIR are needed")
    if a.words and a.broll:
        ap.error("--words is for footage with speech, --broll for footage without it. Use one of them")
    brief = atlas_bridge.parse_direction(read_brief(a.yon)) if a.yon else {}
    fmt = a.format or brief.get("format") or autoplan.suggest(a.niche or "creator")[0]
    card = _read_object(a.card, "card") if a.card else None
    if not a.broll:
        media.probe(a.raw)  # a wrong path is said before the large download that require_ml may ask for
        preflight.require_ml(speech=not a.words)
    rec = run(
        a.raw, a.out, a.start, a.end, a.size, a.profile, a.rounds, fmt, card, a.music, a.transition, a.yon, a.stills_only,
        broll=a.broll, allow_silent=a.allow_silent, whisper=a.whisper, language=a.language.strip().lower() if a.language else None, words_path=a.words,
    )
    keys = ("status", "plan_errors", "reasons", "warnings", "rounds", "output", "receipt", "stills_sheet", "approval_html")
    print(json.dumps({k: rec[k] for k in keys if k in rec}, ensure_ascii=False))
    return 0 if rec.get("status") in (*VERIFIED, "STILLS_READY") else 1


if __name__ == "__main__":
    raise SystemExit(main())
