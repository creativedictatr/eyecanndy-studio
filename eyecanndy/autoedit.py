"""Automatic edit pipeline: raw clip -> cut -> prep -> plan -> stills/build -> repair -> receipt."""

from __future__ import annotations

import argparse
import hashlib
import html
import itertools
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

from eyecanndy import (
    atlas_bridge,
    autocut,
    autoplan,
    core,
    faces,
    interchange,
    music,
    opportunities,
    review,
    station,
    still,
)
from eyecanndy.build import build

HERE = Path(__file__).resolve().parent


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def pcm16k(src: Path) -> bytes:
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(src), "-f", "f32le", "-ac", "1", "-ar", "16000", "-"],
        capture_output=True,
        check=True,
    ).stdout


def transcribe(src: Path, model_name: str | None = None, pcm: bytes | None = None) -> list[dict]:
    import numpy as np
    from faster_whisper import WhisperModel

    pcm = pcm if pcm is not None else pcm16k(src)
    cfg = station.load()["whisper"]
    if cfg["device"] == "cuda":
        station.cuda_preload()
    segs, _ = WhisperModel(model_name or cfg["model"], device=cfg["device"], compute_type=cfg["compute_type"]).transcribe(
        np.frombuffer(pcm, dtype=np.float32), word_timestamps=True
    )
    return tidy_words(
        [{"w": w.word.strip(), "t0": round(w.start, 3), "t1": round(w.end, 3)} for s in segs for w in (s.words or [])]
    )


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


def recorded_year(src: Path) -> int | None:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags=creation_time", "-of", "csv=p=0", str(src)], capture_output=True, text=True, check=False)
    m = re.match(r"((?:19|20)\d{2})-", r.stdout.strip()) if r.returncode == 0 else None
    return int(m.group(1)) if m else None


def plan_words(cut: dict) -> list[dict]:
    return [{"w": w["w"], "t0": w["t0"], "t1": w["t1"]} for w in cut["words"]]


def build_contact_sheet(images: list[Path], out_path: Path, thumb_w: int = 360) -> Path:
    """Arrange key stills side-by-side in a horizontal contact sheet PNG."""
    ims = [Image.open(p).convert("RGB") for p in images]
    if not ims:
        raise ValueError("no images for contact sheet")
    ratio = ims[0].height / ims[0].width
    thumb_h = max(120, round(thumb_w * ratio))
    pad = 16
    sheet = Image.new("RGB", (len(ims) * thumb_w + (len(ims) + 1) * pad, thumb_h + 2 * pad), (14, 17, 24))
    draw = ImageDraw.Draw(sheet)
    for k, im in enumerate(ims):
        x0 = pad + k * (thumb_w + pad)
        sheet.paste(im.resize((thumb_w, thumb_h), Image.LANCZOS), (x0, pad))
        draw.rectangle([x0, pad, x0 + thumb_w - 1, pad + thumb_h - 1], outline=(56, 189, 248), width=2)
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


def write_stills_approval(out: Path, sheet_path: Path, still_paths: list[Path], plan_path: Path, fmt: str) -> Path:
    """Generate offline HTML approval page for key stills prior to full MP4 render."""
    cards = "\n".join(
        f'<div class="card"><img src="{html.escape(p.relative_to(out).as_posix(), quote=True)}"><div class="lbl">{html.escape(p.name, quote=True)}</div></div>'
        for p in still_paths
    )
    out_title = html.escape(out.name, quote=True)
    fmt_esc = html.escape(fmt, quote=True)
    plan_name = html.escape(plan_path.name, quote=True)
    sheet_rel = html.escape(sheet_path.relative_to(out).as_posix(), quote=True)
    cmd_text = html.escape(f"eyecanndy build {out / 'work'} {plan_path} {out / 'out_final.mp4'}", quote=True)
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


def run(
    raw: Path,
    out: Path,
    start: float,
    end: float | None,
    size: str,
    profile_path: Path,
    rounds: int,
    fmt: str = "story",
    card: dict | None = None,
    music_src: str | None = None,
    transition: str | None = None,
    direction_path: Path | None = None,
    stills_only: bool = False,
    broll: bool = False,
    cuts_override: list[float] | None = None,
    allow_silent: bool = False,
) -> dict:
    from eyecanndy.prep import prep

    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    profile = {**json.loads(profile_path.read_text(encoding="utf-8")), "format": fmt}
    if direction_path and direction_path.is_file():
        direction = atlas_bridge.parse_direction(direction_path)
        profile["direction"] = direction
        if fmt == "story" and direction.get("format"):
            fmt = direction["format"]
            profile["format"] = fmt
        if transition is None and direction.get("transition"):
            transition = direction["transition"]
        dir_music = str(direction.get("music") or "").strip()
        if music_src is None and dir_music and dir_music.lower() != "none":
            music_src = dir_music
    if music_src is not None and str(music_src).strip().lower() in ("", "none"):
        music_src = None
    if card:
        profile["person_card"] = card
    if transition:
        profile["transition"] = transition
    if not profile.get("year") and (year := recorded_year(raw)):
        profile["year"] = year

    window = out / "raw_window.mp4"
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", str(start)] + (["-to", str(end)] if end else [])
    cmd += ["-i", str(raw), "-c:v", "libx264", "-crf", "14", "-preset", "medium", "-pix_fmt", "yuv420p"]
    subprocess.run([*cmd, "-c:a", "aac", "-b:a", "192k", str(window)], check=True)
    duration, fps = autocut._probe(window)
    if broll:
        raw_words: list[dict] = []
        asr_warnings: list[str] = []
        (out / "raw_words.json").write_text("[]", encoding="utf-8")
        cut = {
            "keep": [[0.0, round(duration, 4)]],
            "words": [],
            "dropped": [],
            "duration": round(duration, 4),
            "profile": profile.get("cut") or {},
        }
    else:
        pcm = pcm16k(window)
        raw_words = transcribe(window, pcm=pcm)
        (out / "raw_words.json").write_text(json.dumps(raw_words, ensure_ascii=False), encoding="utf-8")
        words, asr_warnings = screen_asr(raw_words, pcm)
        cut = autocut.cut_plan(words, duration, profile.get("cut"), fps)
    old = out / "cut_plan.json"
    same_cut = old.exists() and json.loads(old.read_text(encoding="utf-8"))["keep"] == cut["keep"]
    old.write_text(json.dumps(cut, indent=1, ensure_ascii=False), encoding="utf-8")
    if not cut["keep"]:
        raise RuntimeError("nothing left after cut rules")
    w, h = (int(v) for v in size.split("x"))
    interchange.write_all(cut, fps, window, w, h, duration, out)
    work = out / "work"
    expected = round(cut["duration"] * fps)
    mattes_now = len(list((work / "matte").glob("*.png"))) if (work / "matte").is_dir() else 0
    reuse = same_cut and (work / "words.json").exists() and abs(mattes_now - expected) <= 1
    if not reuse:
        autocut.render_cut(window, cut["keep"], out / "cut.mp4", fps)
        prep_kwargs: dict[str, object] = {"fps": fps, "broll": True} if broll else {"fps": fps}
        prep(str(out / "cut.mp4"), work, 0.0, cut["duration"], size, None, None, **prep_kwargs)
    cut_words = [] if broll else plan_words(cut)
    (work / "words.json").write_text(json.dumps(cut_words, ensure_ascii=False), encoding="utf-8")
    mattes = sorted((work / "matte").glob("*.png"))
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
    plan = autoplan.make_plan(cut_words, len(mattes), fps, (w, h), person, profile, cuts, boxes)
    if music_src:
        plan["music"] = music.plan_music(music_src, cuts, plan["duration"], Path.cwd())

    if stills_only:
        plan_path = out / "plan_r0.json"
        plan_path.write_text(json.dumps(plan, indent=1, ensure_ascii=False), encoding="utf-8")
        dur = float(plan["duration"])
        raw_t = [min(max(0.05, round(dur * q, 2)), max(0.05, dur - 0.05)) for q in (0.12, 0.40, 0.72)]
        times = list(dict.fromkeys(raw_t))
        rendered = still.still_batch(work, plan_path, times, out / "stills")
        sheet = build_contact_sheet(rendered, out / "stills_sheet.png")
        approval = write_stills_approval(out, sheet, rendered, plan_path, fmt)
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
            "source_sha256": _sha(raw),
        }
        approval_json.write_text(json.dumps(approval_payload, indent=2, ensure_ascii=False), encoding="utf-8")
        rec_stills = {
            "source": {"file": raw.name, "sha256": _sha(raw), "window": [start, end]},
            "profile": {"path": str(profile_path), "version": profile.get("version"), "format": fmt},
            "status": "STILLS_READY",
            "plan": str(plan_path),
            "stills": [str(p) for p in rendered],
            "stills_sheet": str(sheet),
            "approval_html": str(approval),
            "stills_approval": str(approval_json),
            "warnings": asr_warnings,
        }
        _write_receipt(out, rec_stills)
        return rec_stills

    history = []
    rec: dict = {}
    for r in range(rounds):
        plan_path = out / f"plan_r{r}.json"
        plan_path.write_text(json.dumps(plan, indent=1, ensure_ascii=False), encoding="utf-8")
        rec = (
            build(work, plan_path, out / f"out_r{r}.mp4", allow_silent=True)
            if allow_silent
            else build(work, plan_path, out / f"out_r{r}.mp4")
        )
        (out / f"receipt_r{r}.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")
        failing = [k for k, v in rec["gates"].items() if v not in ("PASS", "SKIPPED")]
        history.append({"round": r, "status": rec["status"], "failing": failing})
        if rec["status"] in ("OFFLINE_VERIFIED", "OFFLINE_VERIFIED_WITH_SKIPS"):
            break
        nxt = autoplan.repair(plan, rec)
        if nxt is None:
            break
        plan = nxt

    receipt = {
        "source": {"file": raw.name, "sha256": _sha(raw), "window": [start, end]},
        "profile": {"path": str(profile_path), "version": profile.get("version"), "format": fmt},
        "handoff": ["cut.edl", "cut.fcpxml", "cut.otio"],
        "prep_reused": reuse,
        "cut": {"kept_s": cut["duration"], "segments": len(cut["keep"]), "dropped": cut["dropped"]},
        "person": person,
        "faces": face_note,
        "rounds": history,
        "status": rec.get("status"),
        "warnings": asr_warnings + rec.get("warnings", []),
        "output": str(out / f"out_r{history[-1]['round']}.mp4"),
        "output_sha256": rec.get("output_sha256"),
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
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as e:
        res["opportunities"] = {"error": f"{type(e).__name__}: {e}", "ledger": ledger}
    try:
        res["review_page"] = review.page(out, Path(receipt["output"]).name).name
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as e:
        res["review_page"] = {"error": f"{type(e).__name__}: {e}"}
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Automatic Eyecanndy Studio edit pipeline.")
    ap.add_argument("raw", type=Path, nargs="?")
    ap.add_argument("out", type=Path, nargs="?")
    ap.add_argument("--suggest", metavar="NICHE")
    ap.add_argument("--niche")
    ap.add_argument("--format", choices=sorted(autoplan.FORMATS))
    ap.add_argument("--card", type=Path)
    ap.add_argument("--music")
    ap.add_argument("--transition", choices=[*sorted(core.TRANSITIONS), "mix"])
    ap.add_argument("--yon", type=Path, help="optional direction markdown file (yon.md)")
    ap.add_argument("--stills-only", action="store_true", help="render key stills + approval sheet before encoding full video")
    ap.add_argument("--broll", action="store_true", help="skip speech ASR and person matte segmentation (property/product B-roll)")
    ap.add_argument("--allow-silent", action="store_true", help="skip loudness_in_band when silent B-roll has no audio stream")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float)
    ap.add_argument("--size", default=None)
    ap.add_argument("--profile", type=Path, default=HERE / "styles" / "profile.json")
    ap.add_argument("--rounds", type=int, default=3)
    a = ap.parse_args(argv)
    if a.suggest:
        print(json.dumps({"niche": a.suggest, "formats": autoplan.suggest(a.suggest)}))
        return 0
    if not (a.raw and a.out):
        ap.error("RAW and OUT_DIR are needed")
    fmt = a.format or autoplan.suggest(a.niche or "creator")[0]
    size = a.size or ("1920x1080" if fmt == "podcast_16x9" else "1080x1920")
    card = json.loads(a.card.read_text(encoding="utf-8")) if a.card else None
    rec = run(
        a.raw, a.out, a.start, a.end, size, a.profile, a.rounds, fmt, card, a.music, a.transition, a.yon, a.stills_only, broll=a.broll, allow_silent=a.allow_silent
    )
    keys = [k for k in ("status", "warnings", "rounds", "output", "stills_sheet", "approval_html") if k in rec]
    print(json.dumps({k: rec[k] for k in keys}, ensure_ascii=False))
    return 0 if rec.get("status") in ("OFFLINE_VERIFIED", "OFFLINE_VERIFIED_WITH_SKIPS", "STILLS_READY") else 1


if __name__ == "__main__":
    raise SystemExit(main())
