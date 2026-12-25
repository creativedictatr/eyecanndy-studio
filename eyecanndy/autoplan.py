"""Multi-format motion planner for Eyecanndy Studio (12 presets, safe zones, face avoidance)."""

from __future__ import annotations

import bisect
import calendar as _cal
import copy
import functools
import itertools
import math
import re
import statistics
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import NamedTuple

from PIL import Image, ImageFont

from eyecanndy import core

_STOP_WORDS = (
    "a an the and or but if so to of in on at for from by with as is are was were be been am i you he "
    "she it we they me him her us them my your his its our their this that these those there here "
    "what which who do does did have has had not no yes just very really can will would should could "
    "get got go going all any some more most many much one up out about into over then than also too "
    "hi hey oh okay you're it's i'm we're they're don't can't won't "
)
_STOP_WORDS_TR = (
    "bir bu şu ve veya ile ama fakat için gibi çok daha kadar mi mı mu mü de da ki ne ya hem sen biz siz "
    "bana beni sana seni size sizi bize bizi onu ona bunu buna şey evet hayır olarak olan eğer çünkü diye "
    "ise yani işte hadi şimdi sonra"
)
STOP = frozenset(_STOP_WORDS.split()) | frozenset(_STOP_WORDS_TR.split())
STOP |= frozenset(map(core.fold_key, STOP))
PALETTE = [
    ["#9be3ff", "#2f6bff"],
    ["#ffc07a", "#ff4f6d"],
    ["#c8ff9a", "#1fb866"],
    ["#f3b7ff", "#8a3dff"],
]
ZOOM_KW = 1.06
OVERSCAN = 1.03
CORNER_SIDE, CORNER_TOP, CORNER_KEEP = 0.2, 0.1, 10

FORMATS: dict[str, dict] = {
    "fast": {"words_max": 2, "keyword_gap_s": 2.0, "zoom": 1.08, "zoom_in_s": 0.12, "behind_head": True, "punch": 1.15},
    "story": {"words_max": 3, "keyword_gap_s": 2.5, "zoom": ZOOM_KW, "zoom_in_s": 0.25, "behind_head": True, "punch": 1.1},
    "tutorial": {"words_max": 3, "keyword_gap_s": 3.5, "zoom": 1.04, "zoom_in_s": 0.6, "behind_head": True, "punch": 1.06},
    "news": {"words_max": 3, "keyword_gap_s": 99.0, "zoom": 1.0, "zoom_in_s": 0.25, "behind_head": False, "punch": 1.08},
    "kinetic": {
        "words_max": 3,
        "keyword_gap_s": 2.5,
        "zoom": 1.05,
        "zoom_in_s": 0.2,
        "behind_head": True,
        "punch": 1.12,
        "style": "kinetic",
        "grade": {"contrast": 1.08, "saturation": 1.15, "warmth": 0.035},
    },
}
FORMATS["glow"] = {**FORMATS["kinetic"], "look": "glow", "transition": "whip", "opening": True}
FORMATS["ring"] = {**FORMATS["glow"], "ring": True}
FORMATS["luxe"] = {**FORMATS["kinetic"], "look": "luxe", "grade": {"contrast": 1.04, "saturation": 1.06, "warmth": 0.02}}
FORMATS["ad_pro"] = {
    **FORMATS["glow"],
    "look": "ad_pro",
    "zoom": 1.07,
    "zoom_in_s": 0.16,
    "transition": "whip",
    "default_size": [1080, 1920],
}
FORMATS["realtor_3d"] = {
    **FORMATS["luxe"],
    "look": "realtor_3d",
    "transition": "wipe",
    "default_size": [1080, 1920],
}
FORMATS["vox_collage"] = {
    **FORMATS["kinetic"],
    "look": "vox_collage",
    "zoom": 1.03,
    "punch": 1.04,
    "default_size": [1080, 1920],
}
FORMATS["podcast_16x9"] = {
    **FORMATS["tutorial"],
    "look": "podcast_16x9",
    "words_max": 4,
    "zoom": 1.03,
    "punch": 1.04,
    "behind_head": False,
    "default_size": [1920, 1080],
}

TRANSITION_MIX = ["flash", "wipe", "spin"]
TRANSITION_S = {"flash": 0.2, "wipe": 0.3, "spin": 0.36}
SKY = {"color": "#2fa8ff", "glow": "rgba(92,200,255,.95)", "glare": True}
LUXE_FILLS = [
    {"gradient": ["#f6efff", "#b47cff"]},
    {"color": "#ff5fd2", "glow": "rgba(255,95,210,.85)"},
    {"color": "#63ddd6"},
    {"color": "#ffffff"},
]
LUXE_STRONG = {"gradient": ["#ffffff", "#ff4fc8"], "glow": "rgba(255,90,210,.9)"}
LUXE_NUMBER = {"gradient": ["#f4ecff", "#b98dff"], "glow": "rgba(255,95,210,.75)"}
LUXE_NEG = {"color": "#ececf1"}
NEGATIONS = {"not", "never", "değil", "asla"}
HALO = {"color": "#ff4fd8", "glow": "rgba(255,79,216,.95)"}
HERO_GAP_S = 2.4
HERO_HOLD_S = 1.3
EXIT_S = 0.28
LEAD_OUT_S = 0.12
LEAD_RISE_S = 0.16
LEAD_READ_S = 0.3
FACE_PAD = 0.15
LEAD_FLOOR_S = 0.2
LEAD_SOLO_S = 0.6
PILL_PITCH = 100
CARD_HALF = (335, 230)

NICHES = {
    "creator": ["kinetic", "ring", "glow"],
    "realtor": ["realtor_3d", "luxe", "glow"],
    "product": ["ad_pro", "kinetic", "fast"],
    "marketer": ["ad_pro", "vox_collage", "tutorial"],
    "educator": ["vox_collage", "tutorial", "kinetic"],
    "podcaster": ["podcast_16x9", "story", "news"],
}

BIG_WORDS = {
    "not", "never", "no", "nothing", "top", "best", "awesome", "huge", "free", "only", "new",
    "değil", "asla", "hiçbir", "ücretsiz", "bedava", "yeni", "sadece",
}
FILLS = [
    {"color": "#5c1a9f"},
    {"gradient": ["#ffe36b", "#f6a300"]},
    {"gradient": ["#ffd6f0", "#ff6fc3", "#d8459f"], "glow": "rgba(255,255,255,.85)"},
]
RED = {"color": "#e8231f"}
MONTHS = {
    m: (k + 1, m[:3].upper())
    for k, m in enumerate(
        ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
    )
}

LIST_LEAD = {"have", "has", "had", "with", "include", "includes", "including", "offer", "offers", "featuring", "features", "like"}
LIST_TRIM = {"and", "or", "plus", "a", "an", "the", "even", "also", "then"}
NOT_ITEM = {"i", "you", "we", "they", "he", "she", "if", "i'm", "you're", "we're", "they're", "it's", "that's", "let's", "when", "because", "but", "so", "us", "me", "ours", "mine", "yours"}
INTERJECTIONS = {"yes", "no", "so", "well", "now", "okay", "ok", "yeah", "oh", "hi", "hey", "finally", "first", "also", "plus", "then", "next", "lastly", "honestly"}
PREPS = {"in", "on", "at", "for", "with", "of", "to", "from", "into", "by"}
_DAY = re.compile(r"^(\d{1,2})(st|nd|rd|th)?$")
_TIME = re.compile(r"^(\d{1,2})(:\d{2})?$")
_TIME_GLUED = re.compile(r"^(\d{1,2}(?::\d{2})?)(am|pm)$")

TR_LETTERS = frozenset("çğıöşüÇĞİÖŞÜ")
TR_MARKERS = frozenset({"bir", "ve", "bu", "ile", "ama", "gibi", "daha", "kadar", "var", "yok", "mi", "sizi", "bizi", "beni", "bana", "bunu", "evet", "hayır"})
TR_MONTHS = ["ocak", "şubat", "mart", "nisan", "mayıs", "haziran", "temmuz", "ağustos", "eylül", "ekim", "kasım", "aralık"]
TR_CASE = {"ta", "te", "da", "de", "tan", "ten", "dan", "den", "ın", "in", "un", "ün", "a", "e", "ya", "ye"}
TR_TRIM = {"ve", "veya", "ya", "da", "de", "hem", "bir", "ayrıca", "hatta", "artı"}
TR_TAIL = {"var", "yok", "mevcut", "olacak", "olacaktır", "olur", "oluyor", "bulunuyor", "bulunur", "bulunmakta", "bulunmaktadır", "sunuyoruz", "sunuyor", "sunulacak", "veriyoruz", "bekliyor"}
TR_NOT_ITEM = {"ben", "sen", "biz", "siz", "beni", "seni", "bizi", "sizi", "bana", "sana", "bize", "size", "bunu", "şunu", "onu", "eğer", "çünkü", "ama", "fakat", "ancak", "yani", "ki", "diye", "bence", "sizce"}
TR_INTERJECTIONS = {"evet", "hayır", "tamam", "peki", "şimdi", "sonra", "ayrıca", "önce", "son", "hadi", "merhaba", "selam", "yani", "işte"}
_TR_CLAUSE = re.compile(r"(yor(um|uz|sun|sunuz|lar)?|s[ae]n[ıi]z|[ae]c[ae]ğ[ıi][mz]|[ae]y[ıi]n([ıi]z)?|[dt][ıiuü][mk])$")
TR_NOUNS = {"yardım", "adım", "takım", "artık", "etik", "estetik", "plastik", "otomatik", "romantik", "akustik", "lojistik", "butik", "antik", "mutfak", "sayın"}
_TR_VERB = re.compile(_TR_CLAUSE.pattern[:-2] + r"|[ae]y[ıi]m|[ae]l[ıi]m)$")
_TR_PAST = re.compile(r"[dt][ıiuü]$")
TR_NOUNS_DI = {"parti", "kredi", "garanti", "çatı", "batı", "kedi", "altı", "yedi", "kutu", "ordu", "örtü", "tatlı"}
TR_POSTPOSITIONS = {"için", "gibi", "kadar", "ile", "diye", "göre", "karşı"}
TR_PLACES = {"caddesi", "bulvarı", "mahallesi", "sokağı", "meydanı", "parkı", "stadı", "stadyumu", "üniversitesi", "köprüsü", "sitesi", "apartmanı", "durağı", "istasyonu"}
_TR_CLOCK = re.compile(r"^(\d{1,2})([:.])(\d{2})$")
_CAPS = r"[\"'“”]?[A-ZÇĞİÖŞÜ]{2,}[\"'“”]?"
TR_COMMON = frozenset({"yeni", "fiyat", "fiyatı", "tl", "lira", "dakika", "metrekare", "daire", "uygun", "bina", "oda", "ev", "evi", "kat", "tapu"})
TR_CALL = {"ara", "arayın", "arayınız", "arayabilirsiniz", "arayabilirsin"}
TR_FOLLOW = {"et", "edin", "ediniz", "etmeyi", "edebilirsiniz"}
TR_SEND = {"at", "atın", "atınız", "atabilirsiniz", "gönder", "gönderin", "gönderebilirsiniz", "yaz", "yazın"}
_TR_NEG_ASK = re.compile(r"(yaz|ara|at|gönder|et|tıkla|bas|gel)(m[ae](y[ıi]n(ız|iz)?|s[ıi]n(lar|ler|ız|iz)?|m[ae]l[ıi].*|z.*)?|m[ıi]yor.*)")


def _clean(w: str) -> str:
    return re.sub(r"[^\w$%'-]", "", w)


def _bare(w: str) -> str:
    return re.sub(r"[.,!?;:]+$", "", w)


def _face(w: str) -> str:
    return re.sub(r"^[\"'“”‘’(\[]+|[\"'“”‘’)\].,!?;:]+$", "", w)


def _fold(w: str) -> str:
    return core.tr_lower(_clean(re.split(r"['’]", w)[0]))


def _key(w: str) -> str:
    return core.fold_key(_clean(w))


def _suffix(w: str) -> str:
    parts = re.split(r"['’]", _bare(w))
    return core.tr_lower(parts[1]) if len(parts) > 1 else ""


def _chest_word(word: dict) -> str:
    return word.get("shown") or _bare(word["w"])


def suggest(niche: str) -> list[str]:
    return list(NICHES.get(niche, NICHES["creator"]))


def is_turkish(words: list[dict]) -> bool:
    if not words:
        return False

    def hit(k: int) -> bool:
        w, f = words[k]["w"], _fold(words[k]["w"])
        prev = words[k - 1]["w"] if k else ""
        return bool(
            TR_LETTERS & set(w)
            or f in TR_MARKERS
            or f in TR_COMMON
            or (len(f) >= 6 and _TR_VERB.search(f))
            or (re.fullmatch(r"\d+\.", prev) and w[:1].islower())
            or (f in ("bin", "milyon") and re.fullmatch(r"\d{1,3}(,\d+)?", prev))
        )

    hits = sum(hit(k) for k in range(len(words)))
    return hits >= (1 if len(words) <= 5 else 2) and hits >= 0.2 * len(words)


def upper(text: str, tr: bool = False) -> str:
    return text.replace("i", "İ").replace("ı", "I").upper() if tr else text.upper()


def _tr_tag(words: list[dict], i: int) -> bool:
    return i + 1 < len(words) and _fold(words[i]["w"]) == "değil" and _fold(words[i + 1]["w"]) in ("mi", "mı", "mi?", "mı?")


def _tr_verb(words: list[dict], i: int) -> bool:
    x = _fold(words[i]["w"])
    return len(x) >= 6 and x not in TR_NOUNS and bool(_TR_VERB.search(x)) and is_turkish(words)


def _sentences(words: list[dict]) -> list[list[int]]:
    out: list[list[int]] = [[]]
    for i, w in enumerate(words):
        out[-1].append(i)
        if re.search(r"[.!?]$", w["w"]):
            out.append([])
    return [s for s in out if s]


def _item(words: list[dict], ids: list[int]) -> dict | None:
    ids = list(ids)
    while ids and _clean(words[ids[0]]["w"]).lower() in LIST_TRIM:
        ids.pop(0)
    if len(ids) > 7:
        return None
    if len(ids) > 4:
        p = next((n for n in range(2, len(ids)) if _clean(words[ids[n]]["w"]).lower() in PREPS), None)
        ids = ids[:p] if p else ids
    low = [_clean(words[i]["w"]).lower() for i in ids]
    if not ids or len(ids) > 5 or any(x in NOT_ITEM for x in low):
        return None
    if len(ids) == 1 and low[0] in INTERJECTIONS:
        return None
    text = " ".join(_chest_word(words[i]) for i in ids)
    return {"text": text[:1].upper() + text[1:], "t": words[ids[0]]["t0"], "i0": ids[0], "i1": ids[-1]}


def _tr_item(words: list[dict], ids: list[int], last: bool) -> dict | None:
    ids = list(ids)
    colon = next((n for n, i in enumerate(ids[:-1]) if words[i]["w"].endswith(":")), None)
    if colon is not None:
        ids = ids[colon + 1 :]
    while ids and _fold(words[ids[0]]["w"]) in TR_TRIM:
        ids.pop(0)
    while last and ids and _fold(words[ids[-1]]["w"]) in TR_TAIL:
        ids.pop()
    low = [_fold(words[i]["w"]) for i in ids]
    clause = any(len(x) >= 6 and x not in TR_NOUNS and _TR_CLAUSE.search(x) for x in low)
    if not ids or len(ids) > 5 or clause or any(x in TR_NOT_ITEM | TR_TAIL | TR_POSTPOSITIONS for x in low):
        return None
    if len(ids) == 1 and (low[0] in TR_INTERJECTIONS or (_TR_PAST.search(low[0]) and low[0] not in TR_NOUNS_DI)):
        return None
    text = " ".join(_chest_word(words[i]) for i in ids)
    return {"text": upper(text[:1], True) + text[1:], "t": words[ids[0]]["t0"], "i0": ids[0], "i1": ids[-1]}


def _tr_counted(words: list[dict], sent: list[int]) -> list[list[int]] | None:
    starts = [n for n, i in enumerate(sent) if re.fullmatch(r"\d{1,3}", words[i]["w"])]
    if len(starts) < 2:
        return None
    return [sent[a:b] for a, b in zip(starts, [*starts[1:], len(sent)], strict=True)]


def _tr_lists(words: list[dict], max_items: int) -> list[dict]:
    found = []
    for sent in _sentences(words):
        segs: list[list[int]] = [[]]
        for i in sent:
            segs[-1].append(i)
            if re.search(r"[,;]$", words[i]["w"]) and i != sent[-1]:
                segs.append([])
        counted = len(segs) == 1 and _tr_counted(words, sent)
        if counted:
            segs = counted
        tail = segs[-1]
        ve = next((n for n in range(len(tail) - 1, 0, -1) if _fold(words[tail[n]]["w"]) in ("ve", "veya")), None)
        closed = _fold(words[tail[-1]]["w"]) in TR_TAIL
        if ve is None and not closed:
            continue
        if ve is not None:
            segs[-1:] = [tail[:ve], tail[ve:]]
        items = [_tr_item(words, seg, seg is segs[-1]) for seg in segs]
        if counted:
            items = [None if it and _TR_PAST.search(_fold(words[it["i1"]]["w"])) else it for it in items]
        best: list[dict] = []
        run: list[dict] = []
        for it in [*items, None]:
            if it is None:
                best, run = (run if len(run) > len(best) else best), []
            else:
                run.append(it)
        if len(best) >= 3:
            best = best[:max_items]
            end = sent[-1] if best[-1] is items[-1] else best[-1]["i1"]
            found.append({"items": best, "i0": best[0]["i0"], "i1": end})
    return found


def spoken_lists(words: list[dict], max_items: int = 5) -> list[dict]:
    if is_turkish(words):
        return _tr_lists(words, max_items)
    found = []
    for sent in _sentences(words):
        segs: list[list[int]] = [[]]
        for i in sent:
            segs[-1].append(i)
            if re.search(r"[,;]$", words[i]["w"]) and i != sent[-1]:
                segs.append([])
        plain = [_item(words, seg) for seg in segs]
        best: list[dict] = []
        for a, seg in enumerate(segs):
            leads = [n for n, i in enumerate(seg[:-1]) if _clean(words[i]["w"]).lower() in LIST_LEAD]
            first = next((it for n in leads if (it := _item(words, seg[n + 1 :]))), None) if leads else plain[a]
            if first is None:
                continue
            run = [first]
            for it in plain[a + 1 :]:
                if it is None:
                    break
                run.append(it)
            if len(run) > len(best):
                best = run
        if len(best) >= 3:
            best = best[:max_items]
            found.append({"items": best, "i0": best[0]["i0"], "i1": best[-1]["i1"]})
    return found


def _time_at(words: list[dict], i: int) -> tuple[str, int] | None:
    if i >= len(words):
        return None
    tok = _bare(words[i]["w"]).lower()
    m = _TIME_GLUED.match(tok.replace(".", ""))
    if m:
        return f"{m.group(1)} {m.group(2).upper()}", i
    if _TIME.match(tok) and i + 1 < len(words):
        ap = _bare(words[i + 1]["w"]).lower().replace(".", "")
        if ap in ("am", "pm"):
            return f"{tok} {ap.upper()}", i + 1
    return None


def _tr_month(w: str) -> str | None:
    root = _fold(w)
    for m in TR_MONTHS:
        if root == m or (root.startswith(m) and root[len(m) :] in TR_CASE):
            return m.capitalize()
    return None


def _tr_time(words: list[dict], i: int, dot_ok: bool, bare_ok: bool) -> tuple[str, str] | None:
    if i >= len(words):
        return None
    root, suf = re.split(r"['’]", _bare(words[i]["w"]))[0], _suffix(words[i]["w"])
    m = _TR_CLOCK.match(root)
    if m and int(m.group(1)) < 24 and int(m.group(3)) < 60:
        if m.group(2) == ":" or dot_ok or suf in TR_CASE:
            return f"{m.group(1)}:{m.group(3)}", suf
        return None
    if bare_ok and root.isdigit() and int(root) < 24:
        return f"{root}:00", suf
    return None


def _tr_dates(words: list[dict]) -> list[dict]:
    out: list[dict] = []
    low = [_fold(w["w"]) for w in words]
    closing = ("arasında", "arası", "kadar")
    i = 0
    while i < len(words):
        day = re.split(r"['’]", _bare(words[i]["w"]))[0]
        month = _tr_month(words[i + 1]["w"]) if i + 1 < len(words) else None
        place = low[i + 2 : i + 3] and low[i + 2] in TR_PLACES
        if month and day.isdigit() and 1 <= int(day) <= 31 and not place:
            off = i + 2 < len(words) and low[i + 2] == "değil" and not _tr_tag(words, i + 2)
            out.append({"text": f"{int(day)} {month}" + (" değil" if off else ""), "icon": "cal", "t": words[i]["t0"], "i0": i, "i1": i + 2 if off else i + 1, **({"negated": True} if off else {})})
            i += 3 if off else 2
            continue
        saat = low[i] == "saat" and not (i and low[i - 1].isdigit())
        j = i + 1 if saat else i
        tm = _tr_time(words, j, dot_ok=saat, bare_ok=saat)
        if tm:
            label, end = tm[0], j
            k = None
            if low[end + 1 : end + 2] and low[end + 1] in ("ile", "ve", "-", "–"):
                k = end + 2
            elif tm[1] in ("dan", "den", "tan", "ten"):
                k = end + 1
            if k is not None:
                tm2 = _tr_time(words, k, dot_ok=True, bare_ok=low[k + 1 : k + 2] != [] and low[k + 1] in closing)
                if tm2:
                    label, end = f"{label} – {tm2[0]}", k
                    if low[end + 1 : end + 2] and low[end + 1] in closing:
                        end += 1
            out.append({"text": label, "icon": "clock", "t": words[i]["t0"], "i0": i, "i1": end})
            i = end + 1
            continue
        i += 1
    return out


def said_dates(words: list[dict]) -> list[dict]:
    if is_turkish(words):
        return _tr_dates(words)
    out: list[dict] = []
    i = 0
    while i < len(words):
        name = _clean(words[i]["w"]).lower()
        nxt = _bare(words[i + 1]["w"]) if i + 1 < len(words) else ""
        if name in MONTHS and _DAY.match(nxt):
            out.append({"text": f"{name.capitalize()} {nxt}", "icon": "cal", "t": words[i]["t0"], "i0": i, "i1": i + 1})
            i += 2
            continue
        tm = _time_at(words, i)
        if tm:
            label, end = tm
            link = _bare(words[end + 1]["w"]).lower() if end + 1 < len(words) else ""
            tm2 = _time_at(words, end + 2) if link in ("to", "until", "till", "through", "-") else None
            if tm2:
                label, end = f"{label} – {tm2[0]}", tm2[1]
            out.append({"text": label, "icon": "clock", "t": words[i]["t0"], "i0": i, "i1": end})
            i = end + 1
            continue
        i += 1
    return out


def _called_off_en(words: list[dict], low: list[str], i: int) -> bool:
    for j in range(i - 1, max(-1, i - 4), -1):
        if re.search(r"[.,!?;:]$", words[j]["w"]):
            return False
        if low[j] in ("don't", "dont", "not", "never", "no"):
            return True
    return False


def _tr_cta(words: list[dict], tail_s: float) -> dict | None:
    end = words[-1]["t1"]
    low = [_fold(w["w"]) for w in words]

    def pill(text: str, icon: str | None, i0: int, i1: int) -> dict:
        return {"text": text, "icon": icon, "t": words[i0]["t0"], "i0": i0, "i1": i1}

    for i in range(len(words) - 1):
        if words[i]["t0"] < end - tail_s:
            continue
        nxt = _bare(words[i + 1]["w"])
        caps = nxt.strip("\"'“”") if re.fullmatch(_CAPS, nxt) else None
        write = next((j for j in range(i + 2, min(i + 4, len(words))) if low[j].startswith("yaz")), None)
        if write is not None and _TR_NEG_ASK.fullmatch(low[write]):
            write = None
        if caps and write and low[i].startswith("yorum"):
            return pill(f'Yoruma "{caps}" yaz', "chat", i, write)
        if caps and write and low[i] == "dm":
            return pill(f'DM\'den "{caps}" yaz', "chat", i, write)
        off = low[i + 2 : i + 3] == ["değil"] or any(x.startswith(("tıkla", "bas")) and _TR_NEG_ASK.fullmatch(x) for x in low[i + 2 : i + 4])
        if not off and low[i + 1].startswith("link") and (low[i].startswith("profil") or low[i].startswith(("biyo", "bio"))):
            i1 = i + 2 if low[i + 2 : i + 3] and low[i + 2].startswith("tıkla") else i + 1
            return pill("Profildeki link" if low[i].startswith("profil") else "Biyodaki link", "link", i, i1)
        start = i - 1 if i and low[i - 1] in ("bana", "bize") else i
        if low[i] in ("dm", "mesaj") and low[i + 1] in TR_SEND:
            return pill("DM at" if low[i] == "dm" else "Mesaj at", "chat", start, i + 1)
        if low[i] in ("beni", "bizi") and low[i + 1] in TR_CALL:
            return pill(f"{low[i].capitalize()} ara", "phone", i, i + 1)
        if low[i] == "takip" and low[i + 1] in TR_FOLLOW:
            return pill("Takip et", None, i, i + 1)
    return None


def call_to_action(words: list[dict], tail_s: float = 10.0) -> dict | None:
    if not words:
        return None
    if is_turkish(words):
        return _tr_cta(words, tail_s)
    end = words[-1]["t1"]
    low = [_clean(w["w"]).lower() for w in words]
    for i in range(len(words)):
        if words[i]["t0"] < end - tail_s:
            continue
        nxt = _bare(words[i + 1]["w"]) if i + 1 < len(words) else ""
        caps = nxt.strip("\"'“”") if re.fullmatch(r"[\"'“”]?[A-Z]{2,}[\"'“”]?", nxt) else None
        start = i - 1 if i and low[i - 1] in ("click", "tap", "hit") else i
        if _called_off_en(words, low, i):
            continue
        if low[i] == "link" and "bio" in low[i + 1 : i + 4]:
            k = i + 1 + low[i + 1 : i + 4].index("bio")
            back = next((j for j in range(i - 1, max(-1, i - 4), -1) if low[j] in ("click", "tap", "hit")), i)
            return {"text": "Link in bio", "icon": "link", "t": words[back]["t0"], "i0": back, "i1": k}
        if low[i] == "comment" and caps:
            return {"text": f'Comment "{caps}"', "icon": "chat", "t": words[i]["t0"], "i0": i, "i1": i + 1}
        if low[i] == "dm" and caps:
            return {"text": f'DM "{caps}"', "icon": "chat", "t": words[i]["t0"], "i0": i, "i1": i + 1}
        if low[i] in ("dm", "message") and low[i + 1 : i + 2] == ["me"]:
            return {"text": "DM me", "icon": "chat", "t": words[start]["t0"], "i0": start, "i1": i + 1}
        if low[i] == "contact" and low[i + 1 : i + 2] in (["us"], ["me"]):
            return {"text": f"Contact {low[i + 1]}", "icon": "phone", "t": words[i]["t0"], "i0": i, "i1": i + 1}
        if low[i : i + 4] == ["give", "me", "a", "call"]:
            return {"text": "Call me", "icon": "phone", "t": words[i]["t0"], "i0": i, "i1": i + 3}
    return None


def _number(text: str, tr: bool = False) -> dict | None:
    m = re.fullmatch(r"([$%€₺£]?)(\d{1,3}(?:,\d{3})+|\d{1,3}(?:\.\d{3})+|\d+)([%₺€]?)", text)
    if not m or (m.group(1) and m.group(3)):
        return None
    if (tr and "," in m.group(2)) or re.match(r"0[.,\d]", m.group(2)):
        return None
    if not tr and "." in m.group(2) and (set(m.group(1) + m.group(3)) & set("$€₺£")):
        return None
    digits = re.sub(r"[.,]", "", m.group(2))
    if not m.group(1) and not m.group(3) and digits == m.group(2) and 1900 <= int(digits) <= 2100:
        return None
    out = {"to": int(digits), "comma": digits != m.group(2), "prefix": m.group(1), "suffix": m.group(3), "dur": 0.9}
    if "." in m.group(2):
        out = {"to": out["to"], "comma": True, "sep": ".", "prefix": out["prefix"], "suffix": out["suffix"], "dur": 0.9}
    return out


def _called_off(words: list[dict]) -> set[int]:
    return {k for d in said_dates(words) if d.get("negated") for k in (d["i0"], d["i0"] + 1)}


def keyword_score(words: list[dict], i: int) -> float:
    raw = words[i]["w"]
    t = _key(raw)
    if not t or t in STOP or _tr_verb(words, i):
        return 0.0
    s = 0.0
    if any(c.isdigit() for c in t):
        s += 4
    elif len(t) >= 7:
        s += 1.5
    prev = words[i - 1]["w"] if i else "."
    if raw[:1].isupper() and not re.search(r"[.!?]$", prev):
        s += 2
    if i and _clean(prev).lower() in ("number", "reason"):
        s += 2
    return s


def emphasis(words: list[dict], ids: list[int]) -> int | None:
    best, top = None, 0.0
    off = _called_off(words)
    ids = [i for i in ids if not _tr_tag(words, i) and i not in off and not words[i].get("unsure")]
    for i in ids:
        score = keyword_score(words, i)
        if _key(words[i]["w"]) in BIG_WORDS:
            score = max(score, 2.5)
        if score > top:
            best, top = i, score
    if best is None:
        cand = [i for i in ids if _key(words[i]["w"]) not in STOP and len(_clean(words[i]["w"])) >= 4 and not _tr_verb(words, i)]
        best = max(cand, key=lambda i: len(_clean(words[i]["w"])), default=None)
    return best


def pick_keywords(words: list[dict], min_gap_s: float = 2.5, threshold: float = 1.5) -> list[int]:
    off = _called_off(words) | {i for i, w in enumerate(words) if w.get("unsure")}
    ranked = sorted((i for i in range(len(words)) if i not in off and keyword_score(words, i) >= threshold), key=lambda i: (-keyword_score(words, i), words[i]["t0"]))
    chosen: list[int] = []
    for i in ranked:
        if all(abs(words[i]["t0"] - words[j]["t0"]) >= min_gap_s for j in chosen):
            chosen.append(i)
    return sorted(chosen)


def caption_chunks(words: list[dict], words_max: int = 3, gap_s: float = 0.35) -> list[list[int]]:
    chunks: list[list[int]] = []
    for i, w in enumerate(words):
        prev = words[i - 1] if i else None
        in_run = bool(prev and prev.get("unsure") and w.get("unsure") and not re.search(r"[.,!?;:]$", prev["w"]))
        run = 0
        if w.get("unsure") and not in_run:
            while i + run < len(words) and words[i + run].get("unsure"):
                run += 1
                if re.search(r"[.,!?;:]$", words[i + run - 1]["w"]):
                    break
        new = (
            not chunks
            or len(chunks[-1]) >= words_max
            or (chunks and 1 < run <= words_max and len(chunks[-1]) + run > words_max)
            or (prev and re.search(r"[.,!?;:]$", prev["w"]))
            or (prev and w["t0"] - prev["t1"] > gap_s and not in_run)
        )
        if new:
            chunks.append([i])
        else:
            chunks[-1].append(i)
    return chunks


def corner_side(person: dict, w: int, h: int) -> int:
    off = person["cx"] - w / 2
    if person["head_top"] < CORNER_TOP * h and abs(off) > CORNER_SIDE * w:
        return 1 if off > 0 else -1
    return 0


def person_box(mattes: list[Path]) -> dict:
    tops, bottoms, cxs = [], [], []
    for p in mattes:
        m = core._mask(Image.open(p))
        box = m.getbbox()
        if not box:
            continue
        top, bottom = box[1], box[3]
        head = m.crop((0, top, m.size[0], top + max(1, int(0.12 * (bottom - top))))).getbbox()
        tops.append(top)
        bottoms.append(bottom)
        cxs.append((head[0] + head[2]) / 2 if head else m.size[0] / 2)
    if not tops:
        raise ValueError("no person in the matte")
    top, bottom = int(statistics.median(tops)), int(statistics.median(bottoms))
    return {"head_top": top, "bottom": bottom, "cx": round(statistics.median(cxs)), "face_rows": [top, top + int(0.3 * (bottom - top))], "probe": int(top + 0.1 * (bottom - top))}


def _fit_counts(elements: list[dict], n_frames: int, fps: float) -> None:
    last = (n_frames - 1) / fps
    for e in elements:
        for ln in e.get("lines", []):
            c = ln.get("count")
            if not c:
                continue
            start = ln["t"] - 0.04
            whole = math.floor(min(e["t_out"] - e.get("dur_out", EXIT_S), last) * fps + 1e-6) / fps
            if start + c.get("dur", 0.9) > whole:
                c["dur"] = max(1e-4, math.floor((whole - start) * 1e4) / 1e4)


def _is_name(words: list[dict], e: int | None) -> bool:
    if e is None:
        return False
    prev = words[e - 1]["w"] if e else "."
    w = words[e]["w"]
    return w[:1].isupper() and not re.search(r"[.!?]$", prev) and not any(ch.isdigit() for ch in w)


def _hold(chunks: list[list[int]], words: list[dict], duration: float, min_s: float = 0.8, keep_sentences: bool = False) -> list[list[int]]:
    out: list[list[int]] = []
    for ids in chunks:
        if out:
            prev = out[-1]
            shown = words[ids[0]]["t0"] - words[prev[0]]["t0"]
            ends = keep_sentences and re.search(r"[.!?]$", words[prev[-1]]["w"])
            if shown < min_s and len(prev) + len(ids) <= 6 and not ends:
                out[-1] = prev + ids
                continue
        out.append(list(ids))
    return out


def _lead_em(texts: list[str]) -> float:
    return sum(0.72 if c.isupper() else 0.65 for t in texts for c in t) + 0.28 * len(texts)


def _small(words: list[dict], ids: list[int], size: int) -> dict:
    return {"text": " ".join(_chest_word(words[i]) for i in ids), "font": "serif", "size": size, "t": words[ids[0]]["t0"]}


def _ring_gap(words_txt: list[str], r_size: int, radius: int) -> float:
    total = sum(len(w) for w in words_txt) * 0.58 * r_size
    circ = 2 * math.pi * radius
    return max(0.25, round(circ / max(total, 1.0), 2))


def _ring_run(chunks: list[list[int]], words: list[dict], cal_win: tuple | None, side: dict) -> int | None:
    def plain(ids: list[int]) -> bool:
        a, b = words[ids[0]]["t0"], words[ids[-1]]["t1"]
        return not _is_name(words, emphasis(words, ids)) and not any(MONTHS.get(_clean(words[i]["w"]).lower()) for i in ids) and not (cal_win and a < cal_win[1] and b > cal_win[0])

    best, k = None, 0
    while k < len(chunks):
        j, n = k, 0
        while j < len(chunks) and plain(chunks[j]) and n + len(chunks[j]) <= 9:
            n += len(chunks[j])
            j += 1
            if words[chunks[j - 1][-1]]["t1"] - words[chunks[k][0]]["t0"] >= 2.4:
                break
        if n >= 4:
            dur = words[chunks[j - 1][-1]]["t1"] - words[chunks[k][0]]["t0"]
            if best is None or dur > best[2]:
                best = (k, j, dur)
        k = max(j, k + 1)
    if best is None:
        return None
    a, b, _ = best
    chunks[a:b] = [[i for ids in chunks[a:b] for i in ids]]
    moved = {(kk if kk < a else kk - (b - a - 1)): v for kk, v in side.items()}
    side.clear()
    side.update(moved)
    return a


def _speaking_pill(elements: list[dict], w: int, max_w: float, lim_y0: float, label: str = "Speaking") -> None:
    top = [e for e in elements if e["type"] in ("profile", "calendar")]
    for ph in (e for e in elements if e["type"] in ("combo", "ring", "text3d") and e["id"].startswith(("ph", "ring", "t3d"))):
        a, b = ph["t_in"], ph["t_out"]
        if b - a < 1.0 or any(e["t_in"] < b and a < e["t_out"] for e in top):
            continue
        busy = max(sum(1 for e in elements if e["t_in"] <= t < e["t_out"]) for t in [a + (b - a) * q / 8 for q in range(8)])
        if busy <= 3:
            elements.append({"id": "pill0", "type": "pill", "layer": "back", "text": label, "icon": "speak", "x": round(w / 2 - max_w / 2 + 170), "y": round(lim_y0 + 60), "t_in": a, "t_out": b, "preset": "popIn", "rot0": -6, "sync": ph["sync"]})
            return


def _drawn(t_in: float, t_out: float, fps: float, n_all: int) -> range:
    a = max(0, math.ceil(t_in * fps))
    b = min(n_all, math.ceil(t_out * fps))
    return range(a, max(a, b))


def _feet(kept: list[dict], e: dict) -> list[float]:
    return [c["y"] + sum(ln["size"] for ln in c["lines"]) * 0.95 / 2 + 12 for c in kept if c["type"] == "combo" and c["t_in"] < e["t_out"] and e["t_in"] < c["t_out"]]


def _shift_word_off_faces(e: dict, boxes: list, lim_y0: float, lim_y1: float, default_span: float) -> None:
    """Shift a keyword element vertically clear of 2D face intersections when a free band exists."""
    if not boxes:
        return
    sz = float(e.get("size") or default_span)
    half_h = sz * 0.62 + 12.0
    half_w = min(float(e.get("maxWidth") or 900.0), max(1, len(str(e.get("text", "")))) * sz * 0.85) * 0.5 + 16.0
    wx = float(e.get("x", 540))
    ex0, ex1 = wx - half_w, wx + half_w
    hit_boxes = [bx for bx in boxes if bx[0] < ex1 and ex0 < bx[2]]
    if not hit_boxes:
        return
    y = float(e.get("y", (lim_y0 + lim_y1) / 2))

    def overlaps(yc: float) -> bool:
        ey0, ey1 = yc - half_h, yc + half_h
        return any(bx[1] < ey1 and ey0 < bx[3] for bx in hit_boxes)

    if not overlaps(y):
        return
    lo, hi = lim_y0 + half_h, lim_y1 - half_h
    if hi < lo:
        return
    step = max(14, int(half_h * 0.35))
    candidates = sorted(
        {
            *(y + off for off in range(step, int(hi - y) + step + 1, step) if lo <= y + off <= hi),
            *(y - off for off in range(step, int(y - lo) + step + 1, step) if lo <= y - off <= hi),
        },
        key=lambda c: abs(c - y),
    )
    clear = next((c for c in candidates if not overlaps(c)), None)
    if clear is not None:
        e["y"] = round(clear)


def _off_faces(
    elements: list[dict],
    faces: list | None,
    fps: float,
    lim_y0: float,
    lim_y1: float,
    default_span: float,
    face_rows: list[int] | tuple[int, int] | None = None,
) -> None:
    """Shift front-layer captions and floating widgets clear of EVERY face box and speaker face_rows."""
    if not faces and not face_rows:
        return
    n = len(faces) if faces else 0
    for e in elements:
        is_word = e.get("type") == "word"
        if e.get("layer") == "back" and not is_word:
            continue
        if not is_word and e.get("type") not in ("lead", "combo", "ad_widget", "podcast_frame", "pill", "collage_scene"):
            continue
        boxes: list = []
        if faces and n > 0:
            a = max(0, math.floor(e["t_in"] * fps))
            b = min(n, math.ceil(e["t_out"] * fps))
            boxes = [bx for f in range(a, b) for bx in faces[f]]
        if not boxes and not face_rows:
            continue
        if is_word:
            _shift_word_off_faces(e, boxes, lim_y0, lim_y1, default_span)
            continue
        if e.get("h"):
            half_h = float(e["h"]) * 0.56 + 12.0
        elif e.get("type") == "combo":
            half_h = sum(ln["size"] for ln in e.get("lines", [])) * 0.54 + 14.0
        else:
            half_h = max(34.0, float(e.get("size") or default_span) * 0.72 + 8.0)
        y = float(e.get("y", (lim_y0 + lim_y1) / 2))
        eff_y0 = max(lim_y0 + half_h, float(face_rows[1]) + half_h + 4.0) if (face_rows and y >= face_rows[1]) else (lim_y0 + half_h)

        def overlaps(yc: float, hh: float = half_h, bxs: list = boxes) -> bool:
            ey0, ey1 = yc - hh, yc + hh
            hit_box = any(bx[1] < ey1 and ey0 < bx[3] for bx in bxs)
            hit_rows = bool(face_rows and face_rows[0] < ey1 and ey0 < face_rows[1] + 4.0)
            return hit_box or hit_rows

        if not overlaps(y, half_h, boxes):
            continue
        step = max(14, int(half_h * 0.35))
        candidates = sorted(
            [cand for offset in range(step, int(lim_y1 - eff_y0) + step, step) for cand in (y + offset, y - offset) if eff_y0 <= cand <= lim_y1 - half_h],
            key=lambda c: abs(c - y),
        )
        clear = next((c for c in candidates if not overlaps(c, half_h, boxes)), None)
        if clear is None and e.get("type") == "combo" and e.get("lines"):
            for ln in e["lines"]:
                ln["size"] = max(48, round(ln["size"] * 0.58))
            half_h = sum(ln["size"] for ln in e["lines"]) * 0.54 + 14.0
            eff_y0 = max(lim_y0 + half_h, float(face_rows[1]) + half_h + 4.0) if (face_rows and y >= face_rows[1]) else (lim_y0 + half_h)
            candidates = sorted(
                [cand for offset in range(14, int(lim_y1 - eff_y0) + 14, 14) for cand in (y + offset, y - offset) if eff_y0 <= cand <= lim_y1 - half_h],
                key=lambda c: abs(c - y),
            )
            clear = next((c for c in candidates if not overlaps(c, half_h, boxes)), None)
        if clear is not None:
            e["y"] = round(clear)


def _kinetic(
    words: list[dict],
    duration: float,
    person: dict,
    w: int,
    h: int,
    max_w: float,
    lim_y0: float,
    profile: dict,
) -> list[dict]:
    tr = is_turkish(words)
    span = person["bottom"] - person["head_top"]
    y_head = round(person["head_top"] + 0.06 * span)
    big, small = round(0.28 * w), round(0.1 * w)
    fmt = FORMATS.get(profile.get("format"), {})
    glow = fmt.get("look") == "glow"
    x_mid = round(w / 2)
    width = round(max(0.4 * w, min(0.9 * w, max_w)))
    elements: list[dict] = []
    cal_win: tuple[float, float] | None = None
    for i, wd in enumerate(words):
        m = MONTHS.get(_clean(wd["w"]).lower())
        if not m:
            continue
        said = None
        for x in words[i : i + 4]:
            if x is not wd and re.fullmatch(r"(19|20)\d{2}", _bare(x["w"])):
                said = int(_bare(x["w"]))
                break
            if re.search(r"[.!?]$", x["w"]):
                break
        year = said or profile.get("year")
        if not year:
            continue
        first, days = _cal.monthrange(year, m[0])
        nxt = _clean(words[i + 1]["w"]) if i + 1 < len(words) else ""
        day = int(re.match(r"\d+", nxt).group()) if re.match(r"\d+", nxt) else None
        t_in = round(max(0.0, wd["t0"] - 0.1), 3)
        cal_h = 118 + 54 * math.ceil((first + days) / 7)
        cal = {"id": "cal0", "type": "calendar", "layer": "back", "month": m[1], "year": year, "days": days, "first_weekday": first, "x": x_mid, "y": round(lim_y0 + cal_h / 2 + 12), "t_in": t_in, "t_out": round(min(t_in + 2.6, duration), 3), "preset": "popIn", "sync": i}
        if day and day <= days:
            cal.update(day=day, t_mark=words[i + 1]["t0"])
        elements.append(cal)
        cal_win = (cal["t_in"], cal["t_out"])
        break

    chunks = _hold(caption_chunks(words, 3), words, duration)
    side: dict[int, list[dict]] = {}
    if cal_win is not None:
        cal_el = elements[0]
        m_at = cal_el["sync"]
        k = next(n for n, ids in enumerate(chunks) if m_at in ids)
        own = len(chunks[k]) >= 3 and sum(i < m_at for i in chunks[k]) >= 2
        if not own and k and words[m_at]["t0"] - words[chunks[k - 1][0]]["t0"] <= 2.5 and len(chunks[k - 1]) >= 3 and not _is_name(words, emphasis(words, chunks[k - 1])):
            k -= 1
        if chunks[k][0] < m_at:
            cal_el.update(t_in=round(max(0.0, words[chunks[k][0]]["t0"] - 0.1), 3), sync=chunks[k][0], t_out=round(max(cal_el["t_out"], min(words[m_at]["t0"] + 2.2, duration)), 3))
            cal_win = (cal_el["t_in"], cal_el["t_out"])
        lead = [i for i in chunks[k] if i < m_at][:2]
        if len(lead) == 2 and len(chunks[k]) >= 3:
            vs = round(0.12 * w)
            edges = ((w / 2 - max_w / 2 + vs * 0.6, -90), (w / 2 + max_w / 2 - vs * 0.6, 90))
            for i, (x, rot) in zip(lead, edges, strict=True):
                side.setdefault(k, []).append({"id": f"side{i}", "type": "combo", "layer": "back", "x": round(x), "y": cal_el["y"], "rotate": rot, "lines": [_small(words, [i], vs)], "t_in": round(max(cal_el["t_in"], words[i]["t0"] - 0.05), 3), "t_out": cal_el["t_out"], "preset": "slideUp", "dur_in": 0.01, "sync": i})
            chunks[k] = [i for i in chunks[k] if i not in lead]

    card = profile.get("person_card")
    ring_at = _ring_run(chunks, words, cal_win, side) if fmt.get("ring") else None
    n_big = 0
    for k, ids in enumerate(chunks):
        first, last = words[ids[0]], words[ids[-1]]
        t_in = round(max(0.0, first["t0"] - 0.05), 3)
        nxt = words[chunks[k + 1][0]]["t0"] - 0.05 if k + 1 < len(chunks) else duration
        e = emphasis(words, ids)
        is_name = _is_name(words, e)
        before = [i for i in ids if e is not None and i < e] if e is not None else ids
        after = [i for i in ids if e is not None and i > e]
        lines: list[dict] = []
        if before:
            lines.append(_small(words, before, small if e is not None else round(small * 1.4)))
        if e is not None:
            text = _bare(words[e]["w"])
            if is_name:
                lines.append({"text": text, "font": "serif", "size": round(big * 0.95), "t": words[e]["t0"]})
            else:
                text = upper(text, tr) if len(text) <= 5 else upper(text[:1], tr) + text[1:]
                strong = _key(words[e]["w"]) in BIG_WORDS
                look = RED if strong else FILLS[n_big % len(FILLS)]
                if glow:
                    at = words[e]["t0"] + 0.35
                    exit_at = min(last["t1"] + 0.35, nxt) - 0.28
                    look = {**SKY, "outline_at": round(at, 3)} if strong and at + 0.3 <= exit_at else SKY
                lines.append({"text": text, "font": "black", "size": big, "t": words[e]["t0"], **look})
                n_big += 1
        if after:
            lines.append(_small(words, after, small))
        if glow:
            for ln in lines:
                if ln["font"] == "serif" and not (is_name and ln.get("t") == words[e]["t0"]):
                    ln.update(font="sans", color="#ffffff")
                elif is_name and ln.get("t") == words[e]["t0"] and card and card.get("verified") is True:
                    ln["badge"] = True
        on_cal = cal_win is not None and t_in < cal_win[1] and nxt > cal_win[0]
        elements.extend(side.get(k, []))
        if card and is_name and not any(el["type"] == "profile" for el in elements):
            c_out = min(words[e]["t0"] + 2.2, nxt, duration)
            if cal_win is not None and cal_win[0] > t_in:
                c_out = min(c_out, cal_win[0])
            if c_out - t_in >= 0.7:
                elements.append({"id": "card0", "type": "profile", "layer": "back", **{f: card[f] for f in card if f in ("handle", "name", "posts", "followers", "following", "avatar")}, "x": round(w / 2 - max_w / 2 + CARD_HALF[0]), "y": round(lim_y0 + CARD_HALF[1]), "t_in": t_in, "t_out": round(c_out, 3), "preset": "popIn", "rot0": -12, "rot": -6, "sync": ids[0]})
                if glow and c_out - t_in >= 1.0:
                    elements[-1]["click_at"] = round(c_out - 0.4, 3)
        front = is_name or on_cal
        est_h = sum(ln["size"] for ln in lines) * 0.95
        y_low = round(person["face_rows"][1] + est_h / 2 + 12)
        top_pad = 12 + 0.05 * est_h + (max(ln["size"] for ln in lines) / 6 if glow else 0)
        y_back = max(y_head, round(lim_y0 + est_h / 2 + top_pad))
        if k == ring_at:
            longest = max(len(_bare(words[i]["w"])) for i in ids)
            r_size = max(44, min(64, round(max_w / (1.9 * 0.62 * max(longest, 1)))))
            cx = round(person["cx"])
            room = min(cx - (w / 2 - max_w / 2), (w / 2 + max_w / 2) - cx)
            radius = round(max(160, min(room - r_size * 1.3, 0.36 * w)))
            back_y = person.get("probe", person["face_rows"][0] + 0.3 * (person["face_rows"][1] - person["face_rows"][0]))
            front_y = person["face_rows"][1] + 0.7 * r_size
            ry = max(40.0, (front_y - back_y) / 2)
            tilt = round(math.degrees(math.asin(min(0.9, ry / radius))), 2)
            elements.append({"id": f"ring{k}", "type": "ring", "layer": "both", "x": cx, "y": round(back_y + ry), "radius": radius, "tilt": tilt, "spin": 6, "size": r_size, "front_below": person["face_rows"][1], "gap": _ring_gap([_bare(words[i]["w"]) for i in ids], r_size, radius), "words": [{"text": _bare(words[i]["w"]), "t": words[i]["t0"], **({"color": SKY["color"], "glow": SKY["glow"]} if i == e else {})} for i in ids], "t_in": t_in, "t_out": round(min(last["t1"] + 0.8, nxt), 3), "preset": "slideUp", "sync": ids[0]})
            continue
        elements.append({"id": f"ph{k}", "type": "combo", "layer": "front" if front else "back", "x": x_mid, "y": y_low if front else y_back, "maxWidth": round(width * (0.86 if glow else 1)), "lines": lines, "t_in": t_in, "t_out": round(min(last["t1"] + 0.35, nxt), 3), "preset": "slideUp", "dur_in": 0.01, "sync": ids[0]})
    if glow:
        _speaking_pill(elements, w, max_w, lim_y0, "Konuşuyor" if tr else "Speaking")
    return elements


def _at_cuts(seq: list[dict], words: list[dict], cuts: list[float], fps: float, chest: int, width: float, stacks: list[float], duration: float) -> list[dict]:
    marks = sorted(cuts)
    first = [math.ceil((c - 1e-9) * fps) for c in marks]
    heroes = [e for e in seq if e["type"] != "lead"]
    others = stacks + [e["t_in"] for e in heroes]

    def until(c: int) -> float:
        return math.ceil((first[c] - 1) / fps * 1000) / 1000

    def after(starts: list[float], t: float) -> float:
        return next((x for x in starts if x > t + 1e-6), duration + 0.03)

    def ends(parts: list[list[dict]]) -> list[float]:
        own = sorted(p["t_in"] for ps in parts for p in ps)
        solo = sorted([p["t_in"] for ps in parts for p in ps if not p["id"].startswith("tail")] + stacks)
        return [min(e["t_out"], after(solo if e["type"] == "combo" else sorted(own + stacks), e["t_in"]) - 0.03) for e in heroes] + [after(own, t + 0.1 - 1e-6) for t in stacks]

    def ways(e: dict) -> Iterator[list[dict]]:
        seg = [sum(c <= x["t0"] + 1e-9 for c in marks) for x in e["words"]]
        early = seg[0] > 0 and e["t_in"] < math.floor(first[seg[0] - 1] / fps * 1000) / 1000
        late = sum(until(c) < e["t_out"] for c in range(seg[-1], len(marks)))
        there = list(range(seg[0] - early, seg[-1] + late))
        for r in range(len(there), 0, -1) if len(there) <= 6 else [len(there)]:
            for clear in itertools.combinations(there, r):
                groups: list[list[int]] = [[0]]
                for n in range(1, len(seg)):
                    if any(seg[n - 1] <= c < seg[n] for c in clear):
                        groups.append([])
                    groups[-1].append(n)
                parts, at = [], e["sync"]
                for g in groups:
                    part = [e["words"][n] for n in g]
                    at = next(n for n in range(at, len(words)) if words[n]["t0"] == part[0]["t0"])
                    t_in = e["t_in"] if g[0] == 0 else part[0]["t0"] - 0.05
                    before = [c for c in clear if c < seg[g[0]]]
                    if before:
                        t_in = max(t_in, math.floor(first[before[-1]] / fps * 1000) / 1000)
                    t_out = e["t_out"]
                    behind = [c for c in clear if c >= seg[g[-1]]]
                    if behind:
                        t_out = min(t_out, until(behind[0]))
                    fit = e["size"] if len(part) == len(e["words"]) else min(chest, math.floor(width / _lead_em([x["w"] for x in part])))
                    parts.append({**e, "id": e["id"] if g[0] == 0 else f"{e['id']}_c{seg[g[0]]}", "size": max(e["size"], fit), "t_in": round(t_in, 3), "t_out": t_out, "sync": at, "words": part})
                if not any(e["t_in"] + 1e-6 < t < p["t_in"] + 1e-6 for p in parts for t in others):
                    yield parts
        yield [e]

    def read(p: dict, starts: list[float], alone: bool = True) -> bool:
        if alone and sum(abs(t - p["t_in"]) <= 1e-6 for t in starts) > 1:
            return False
        nxt = next((t for t in starts if t > p["t_in"] + 1e-6), None)
        t_out = round(min(p["t_out"], nxt - 0.03 if nxt is not None else duration, duration), 3)
        latest = t_out - LEAD_OUT_S - LEAD_READ_S - LEAD_RISE_S
        last = max(round(max(p["t_in"] + 0.05, min(x["t0"], latest)), 3) for x in p["words"])
        return t_out - LEAD_OUT_S - LEAD_RISE_S - last >= LEAD_FLOOR_S - 1e-6

    made: list[list[dict]] = [[e] for e in seq]
    held = ends(made)
    for i in sorted(range(len(seq)), key=lambda n: -seq[n]["t_in"]):
        if seq[i]["type"] == "lead":
            rest = stacks + [p["t_in"] for n, parts in enumerate(made) if n != i for p in parts]
            made[i] = next(parts for parts in ways(seq[i]) if parts == [seq[i]] or (all(read(p, sorted(rest + [q["t_in"] for q in parts])) for p in parts) and ends([*made[:i], parts, *made[i + 1 :]]) == held))
    was = sorted([e["t_in"] for e in seq] + stacks)
    now = sorted([p["t_in"] for parts in made for p in parts] + stacks)
    for e, parts in zip(seq, made, strict=True):
        if e["type"] == "lead" and (parts != [e] or read(e, was, False)) and not all(read(p, now, False) for p in parts):
            return list(seq)
    return [p for parts in made for p in parts] if ends(made) == held else list(seq)


def _luxe(
    words: list[dict],
    duration: float,
    person: dict,
    w: int,
    h: int,
    max_w: float,
    lim_y0: float,
    lim_y1: float,
    faces: list | None = None,
    fps: float = 30.0,
    level: Callable[[float, float, float], float] | None = None,
    cuts: list[float] | None = None,
) -> list[dict]:
    tr = is_turkish(words)
    span = person["bottom"] - person["head_top"]
    y_head = round(person["head_top"] + 0.06 * span)
    big, small = round(0.2 * w), round(0.075 * w)
    chest = max(math.ceil(core.min_text_px(w, h) * 1.5), round(0.046 * w))
    face_end = person["face_rows"][1]
    y_cap = round(min(face_end + 0.05 * h + chest / 2, lim_y1 - chest))
    x_mid = round(w / 2)
    width = round(max(0.4 * w, min(0.9 * w, max_w)))
    x_pill = round(min(max(person["cx"], w / 2 - max_w / 2 + 330), w / 2 + max_w / 2 - 330))
    elements: list[dict] = []

    groups = [{"items": [{"text": it["text"], "t": it["t"]} for it in L["items"]], "i0": L["i0"], "i1": L["i1"]} for L in spoken_lists(words)]
    lists = list(groups)
    for d in said_dates(words):
        if any(g["i0"] <= d["i1"] and d["i0"] <= g["i1"] for g in lists):
            continue
        last = groups[-1] if groups else None
        if last and last.get("dates") and d["t"] - words[last["i1"]]["t1"] <= 4.0:
            last["items"].append({"text": d["text"], "t": d["t"], "icon": d["icon"]})
            last["i1"] = d["i1"]
        else:
            groups.append({"items": [{"text": d["text"], "t": d["t"], "icon": d["icon"]}], "i0": d["i0"], "i1": d["i1"], "dates": True})
    groups.sort(key=lambda g: g["i0"])
    cta = call_to_action(words)
    if cta:
        groups = [g for g in groups if g["i1"] < cta["i0"]]
    blocked: set[int] = {i for g in groups for i in range(g["i0"], g["i1"] + 1)}
    room = max(1, int((lim_y1 - face_end - 36) // PILL_PITCH))
    for n, g in enumerate(groups):
        its = g["items"][:room]
        t_in = round(max(0.0, its[0]["t"] - 0.1), 3)
        nxt = groups[n + 1]["items"][0]["t"] - 0.15 if n + 1 < len(groups) else (cta["t"] - 0.15 if cta else duration)
        t_out = round(min(words[g["i1"]]["t1"] + 1.2, nxt, duration), 3)
        top = face_end + 36
        elements.append({"id": f"pills{n}", "type": "pills", "layer": "front", "x": x_pill, "y": round(top + len(its) * PILL_PITCH / 2), "items": its, "t_in": t_in, "t_out": t_out, "preset": "popIn", "dur_in": 0.01, "sync": g["i0"]})
        g["said_by"] = min(t_out, words[g["i1"]]["t1"] + 0.3)
    if cta:
        blocked |= set(range(cta["i0"], cta["i1"] + 1))
        elements.append({"id": "cta0", "type": "pills", "layer": "front", "x": x_mid, "y": round(lim_y1 - PILL_PITCH / 2), "items": [{"text": cta["text"], "t": cta["t"], "icon": cta["icon"], "cta": True}], "t_in": round(max(0.0, cta["t"] - 0.1), 3), "t_out": round(duration, 3), "preset": "popIn", "dur_in": 0.01, "sync": cta["i0"]})
    windows = [(e["t_in"], g["said_by"]) for e, g in zip(elements, groups, strict=False)]
    spoken = [(e["t_in"], words[g["i1"]]["t1"]) for e, g in zip(elements, groups, strict=False)]

    chunks = _hold(caption_chunks(words, 3), words, duration, keep_sentences=True)
    free = [[i for i in ids if i not in blocked] for ids in chunks]
    cands = []
    for k, ids in enumerate(free):
        plain = [i for i in ids if not words[i].get("shown")]
        e = emphasis(words, plain) if plain else None
        weak = e is not None and keyword_score(words, e) <= 0 and len(_clean(words[e]["w"])) < 5 and _key(words[e]["w"]) not in BIG_WORDS
        if e is None or weak or any(a < words[ids[-1]]["t1"] and words[ids[0]]["t0"] < b for a, b in spoken):
            continue
        score = keyword_score(words, e) + (2.5 if _key(words[e]["w"]) in BIG_WORDS else 0.0)
        cands.append((score + (1.0 if k == 0 else 0.0), words[ids[0]]["t0"], k, e))
    heroes: dict[int, int] = {}

    def closes(e: int) -> bool:
        low = _fold(words[e]["w"]) if tr else _clean(words[e]["w"]).lower()
        return low in NEGATIONS and bool(re.search(r"[.!?]$", words[e]["w"]))

    def after_closing(j: int, k: int) -> bool:
        a, b = sorted((j, k))
        ea, eb = (heroes | {k: e})[a], (heroes | {k: e})[b]
        return closes(ea) and words[eb]["t0"] - words[ea]["t0"] >= 1.0

    late: set[int] = set()
    for _score, t, k, e in sorted(cands, key=lambda c: (-c[0], c[1])):
        if all(abs(t - words[free[j][0]]["t0"]) >= HERO_GAP_S or after_closing(j, k) for j in heroes):
            late |= {max(j, k) for j in heroes if abs(t - words[free[j][0]]["t0"]) < HERO_GAP_S}
            heroes[k] = e
    seq: list[dict] = []
    floor = math.ceil(core.min_text_px(w, h) * 1.2)
    n_fill = 0
    for k, ids in enumerate(free):
        if not ids:
            continue
        if k not in heroes:
            caps = [ids[a : a + 2] for a in range(0, len(ids), 2)]
            three = [_bare(words[i]["w"]) for i in caps[-2] + caps[-1]] if len(caps) > 1 and len(caps[-1]) == 1 else None
            if three and width / _lead_em(three) >= floor:
                caps[-2:] = [caps[-2] + caps[-1]]
            for pair in caps:
                a = pair[0] - ids[0]
                sz = chest if len(pair) < 3 else min(chest, math.floor(width / _lead_em(three)))
                seq.append({"id": f"cap{k}_{a}", "type": "lead", "layer": "front", "font": "light", "x": x_mid, "y": y_cap, "size": sz, "t_in": round(max(0.0, words[pair[0]]["t0"] - 0.05), 3), "t_out": round(words[pair[-1]]["t1"] + 0.3, 3), "preset": "slideUp", "dur_in": 0.12, "sync": pair[0], "words": [{"w": _chest_word(words[i]), "t0": words[i]["t0"]} for i in pair]})
            continue
        e = heroes[k]
        text = _bare(words[e]["w"])
        low = _fold(words[e]["w"]) if tr else _clean(words[e]["w"]).lower()
        root = re.split(r"['’]", text)[0]
        count = _number(root, tr=True) if tr else _number(text)
        text = root if tr and count else text
        if count:
            accent = {"text": text, "font": "black", "size": round(big * 1.1), "count": count, **LUXE_NUMBER}
        elif low in NEGATIONS:
            accent = {"text": upper(text, tr), "font": "black", "size": big, **LUXE_NEG}
            if not tr:
                accent["strike_at"] = round(words[e]["t0"] + (0.15 if closes(e) else 0.3), 3)
        elif low in BIG_WORDS:
            accent = {"text": upper(text, tr), "font": "black", "size": round(big * 1.1), **LUXE_STRONG}
        elif _is_name(words, e):
            accent = {"text": text, "font": "serif", "size": big, "color": "#ffffff"}
        else:
            accent = {"text": text, "font": "serif", "size": big, **LUXE_FILLS[n_fill % len(LUXE_FILLS)]}
            n_fill += 1
        accent["t"] = words[e]["t0"]
        before, after = [i for i in ids if i < e], [i for i in ids if i > e]
        lines = ([{**_small(words, before, small), "font": "light"}] if before else []) + [accent]
        est_h = sum(ln["size"] for ln in lines) * 0.95
        top_pad = 12 + 0.05 * est_h + (max(ln["size"] for ln in lines) / 6 if any(ln.get("glow") for ln in lines) else 0)
        y = max(y_head, round(lim_y0 + est_h / 2 + top_pad))
        if before:
            h_s, h_a = small * 1.1, accent["size"] * 0.95
            y_up = person["head_top"] - 8 + (h_a - h_s) / 2
            if y_up - (h_s + h_a) / 2 >= lim_y0 + 10:
                y = round(y_up)
        y = min(y, round(lim_y1 - 1.5 * chest - 12 - est_h / 2))
        first = e if k in late else ids[0]
        seq.append({"id": f"ph{k}", "type": "combo", "layer": "back", "x": x_mid, "y": y, "maxWidth": round(width * 0.9), "lines": lines, "t_in": round(max(0.0, words[first]["t0"] - 0.05), 3), "t_out": round(words[ids[-1]]["t1"] + 0.35, 3), "preset": "slideUp", "dur_in": 0.01, "sync": first})
        if after:
            seq.append({"id": f"cap{k}_t", "type": "lead", "layer": "front", "font": "light", "x": x_mid, "y": y_cap, "size": chest, "t_in": round(max(0.0, words[after[0]]["t0"] - 0.05), 3), "t_out": round(words[after[-1]]["t1"] + 0.3, 3), "preset": "slideUp", "dur_in": 0.12, "sync": after[0], "words": [{"w": _chest_word(words[i]), "t0": words[i]["t0"]} for i in after]})

    hero_starts = sorted([e["t_in"] for e in seq if e["type"] == "combo"] + [a for a, _ in windows])
    for e in seq:
        if e["type"] != "combo":
            continue
        acc = max(e["lines"], key=lambda ln: ln["size"])
        settle = acc["t"] + HERO_HOLD_S
        if acc.get("count"):
            settle = max(settle, acc["t"] + acc["count"]["dur"] + 0.5)
        if acc.get("strike_at") is not None:
            settle = max(settle, acc["strike_at"] + 0.22 + 0.5)
        nxt = next((s for s in hero_starts if s > e["t_in"] + 1e-6), None)
        cap = nxt - 0.03 if nxt is not None else duration
        e["t_out"] = round(min(max(e["t_out"], settle + EXIT_S), cap, duration), 3)

    held: list[dict] = []
    for e in seq:
        host = None if e["type"] == "combo" else next((h for h in seq if h["type"] == "combo" and h["t_in"] - 0.02 <= e["t_in"] < h["t_out"]), None)
        if host is None:
            held.append(e)
            continue
        n = sum(1 for x in held if x["id"].startswith(f"tail{host['id']}"))
        held.append({**e, "id": f"tail{host['id']}" + (f"_{n}" if n else "")})

    joined: list[dict] = []
    for e in held:
        a = joined[-1] if joined else None
        if a is not None and a["type"] == e["type"] == "lead" and len(a["words"]) == 1 and e["t_in"] - a["t_in"] < LEAD_SOLO_S and width / _lead_em([x["w"] for x in a["words"] + e["words"]]) >= floor:
            a["words"] = a["words"] + e["words"]
            a["size"] = min(chest, math.floor(width / _lead_em([x["w"] for x in a["words"]])))
            a["t_out"] = e["t_out"]
            continue
        joined.append(e)
    seq = joined

    ended: dict[str, int] = {}
    n_all = round(duration * fps)
    if cuts:
        was = sorted([e["t_in"] for e in seq] + [a for a, _ in windows])
        uncut = {e["id"]: round(min(e["t_out"], next((s for s in was if s > e["t_in"] + 1e-6), duration + 0.03) - 0.03, duration), 3) for e in seq}
        seq = _at_cuts(seq, words, cuts, fps, chest, width, [a for a, _ in windows], duration)
        ended = {p["id"]: _drawn(0.0, p["t_out"], fps, n_all).stop for p in seq if p["type"] == "lead" and _drawn(0.0, p["t_out"], fps, n_all).stop < _drawn(0.0, uncut[p["id"] if p["id"] in uncut else p["id"].rpartition("_c")[0]], fps, n_all).stop}
    for st in elements[: len(groups)]:
        nxt = min((e["t_in"] for e in seq if e["t_in"] > st["t_in"] + 0.1), default=duration)
        st["t_out"] = round(min(st["t_out"], max(nxt - 0.03, st["items"][-1]["t"] + 0.6)), 3)
    starts = sorted([e["t_in"] for e in seq] + [a for a, _ in windows])
    solo = sorted([e["t_in"] for e in seq if not e["id"].startswith("tail")] + [a for a, _ in windows])
    kept = []
    for e in seq:
        nxt = next((s for s in (solo if e["type"] == "combo" else starts) if s > e["t_in"] + 1e-6), None)
        e["t_out"] = round(min(e["t_out"], nxt - 0.03 if nxt is not None else duration, duration), 3)
        if e["t_out"] - e["t_in"] >= 0.15:
            kept.append(e)
    stacks = elements[: len(groups)]
    kept = [e for e in kept if e["type"] != "lead" or not any(e["t_in"] < st["t_out"] and st["t_in"] < e["t_out"] for st in stacks)]
    low = max((e["y"] + sum(ln["size"] for ln in e["lines"]) * 0.95 / 2 for e in kept if e["type"] == "combo"), default=0)
    y_line = round(min(max(y_cap, low + 12 + chest / 2), lim_y1 - chest))
    for e in kept:
        if e["type"] == "lead":
            e["y"] = y_line
            e["dur_out"] = LEAD_OUT_S
            hold = LEAD_FLOOR_S if e["id"] in ended and ended[e["id"]] == _drawn(0.0, e["t_out"], fps, n_all).stop else LEAD_READ_S
            latest = e["t_out"] - LEAD_OUT_S - LEAD_READ_S - LEAD_RISE_S
            last = e["t_out"] - LEAD_OUT_S - hold - LEAD_RISE_S
            for k, x in enumerate(e["words"]):
                lim = last if k == len(e["words"]) - 1 else latest
                x["t0"] = round(max(e["t_in"] + 0.05, min(x["t0"], lim)), 3)
            if level:
                face_a, face_b = person["face_rows"]
                own = face_b + FACE_PAD * (face_b - face_a) + 0.6 * chest
                top = math.ceil(max([lim_y0 + chest / 2, own, *(f + chest / 2 for f in _feet(kept, e))]))
                e["y"] = round(min(max(level(y_line, e["t_in"], e["t_out"]), top), y_line))
    kept = [e for e in kept if e["type"] != "lead" or e["t_out"] - LEAD_OUT_S - LEAD_RISE_S - max(x["t0"] for x in e["words"]) >= LEAD_FLOOR_S - 1e-6]
    if faces:
        _off_faces(kept, faces, fps, lim_y0, lim_y1 - chest, chest, face_rows=person["face_rows"])
    halos = []
    for e in kept:
        num = next((ln for ln in e.get("lines", []) if ln.get("count")), None)
        if num:
            cy = (person["face_rows"][0] + person["face_rows"][1]) / 2
            r = min(0.3 * w, person["cx"] - (w / 2 - max_w / 2) - 20, (w / 2 + max_w / 2) - person["cx"] - 20, cy - lim_y0 - 20)
            if r < 120:
                continue
            halos.append({"id": f"halo{e['id']}", "type": "halo", "layer": "back", "x": round(person["cx"]), "y": round(cy), "radius": round(r), "t_in": e["t_in"], "t_out": e["t_out"], "preset": "draw", "dur_in": 0.2, "sync": e["sync"], **HALO})
    return elements + halos + kept


def _basic_captions(
    words: list[dict],
    duration: float,
    person: dict,
    w: int,
    h: int,
    max_w: float,
    lim_y0: float,
    lim_y1: float,
    words_max: int,
    cap_font_px: int | None = None,
) -> list[dict]:
    cap_size = cap_font_px or max(math.ceil(core.min_text_px(w, h) * 1.45), round(0.044 * min(w, h)))
    face_end = person["face_rows"][1]
    y_cap = round(min(face_end + 0.06 * h + cap_size / 2, lim_y1 - cap_size))
    chunks = caption_chunks(words, words_max)
    els: list[dict] = []
    for k, ids in enumerate(chunks):
        t_in = round(max(0.0, words[ids[0]]["t0"] - 0.05), 3)
        nxt = words[chunks[k + 1][0]]["t0"] - 0.04 if k + 1 < len(chunks) else duration
        t_out = round(min(max(words[ids[-1]]["t1"] + 0.28, t_in + 0.35), nxt, duration), 3)
        if t_out - t_in < 0.2:
            continue
        els.append({
            "id": f"cap{k}",
            "type": "lead",
            "layer": "front",
            "font": "light",
            "x": round(w / 2),
            "y": y_cap,
            "size": min(cap_size, max(math.ceil(core.min_text_px(w, h)), math.floor(max_w / max(1.0, _lead_em([_bare(words[i]["w"]) for i in ids]))))),
            "t_in": t_in,
            "t_out": t_out,
            "preset": "slideUp",
            "dur_in": 0.12,
            "dur_out": LEAD_OUT_S,
            "sync": ids[0],
            "words": [{"w": _chest_word(words[i]), "t0": words[i]["t0"]} for i in ids],
        })
    return els


class _Amount(NamedTuple):
    first: int  # the words it spans
    last: int
    text: str  # as it was said or written, without a Turkish case ending
    value: float
    currency: str


_SCALES = {"k": 1e3, "bin": 1e3, "thousand": 1e3, "m": 1e6, "mn": 1e6, "milyon": 1e6, "million": 1e6, "bn": 1e9, "milyar": 1e9, "billion": 1e9}
_CURRENCIES = {
    "₺": "₺", "tl": "₺", "try": "₺", "lira": "₺",
    "$": "$", "usd": "$", "dolar": "$", "dollar": "$", "dollars": "$",
    "€": "€", "eur": "€", "euro": "€", "euros": "€", "avro": "€",
    "£": "£", "gbp": "£", "sterlin": "£",
}  # fmt: skip
_NUM = r"\d+(?:[.,]\d+)*"
_SCALED = rf"{_NUM}(?:\s?(?:{'|'.join(sorted(_SCALES, key=len, reverse=True))})(?!\w))?"
_ENDING = r"(?:['’]\w{1,6}|y?[ae]|[dt][ae]n?|l[iu]k|s[iu]|n[iu]n|l[ae]r\w*)?(?!\w)"
_AMOUNT = re.compile(
    rf"(?<![\w.,-])(?:([$€£₺])\s?|((?-i:TL|USD|EUR|GBP|TRY))\s)?({_SCALED}(?:\s{_SCALED})*)"
    rf"(?:\s?([$€£₺])|\s?((?-i:TRY)|TL|USD|EUR|GBP|lira|dolar|dollars?|euros?|avro|sterlin){_ENDING})?(?![\w]|[.,]\d)",
    re.IGNORECASE,
)
_BETWEEN = r"(?:[-–—]|to|and|or|ile|ila|veya|ya da)"
_RANGE_ENDS = re.compile(rf"\d\S*(?:\s+\w+)?\s*{_BETWEEN}\s*$", re.IGNORECASE)
_RANGE_GOES_ON = re.compile(rf"\s*{_BETWEEN}\s*[$€£₺]?\s?\d", re.IGNORECASE)
_NUMBER_WORD = re.compile(rf"(?<!\w)(?:{'|'.join(_SCALES)}|hundred|yüz|buçuk|\d+)$", re.IGNORECASE)


def _digits(num: str) -> float | None:
    """48.500 and 48,500 are the same figure, 2,5 and 2.5 too. 1.299.50 is neither: None."""
    m = re.fullmatch(r"([1-9]\d{0,2}(?:\.\d{3})+|\d+)(?:,(\d{1,2}))?", num) or re.fullmatch(r"([1-9]\d{0,2}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?", num)
    return float(re.sub(r"\D", "", m.group(1)) + "." + (m.group(2) or "0")) if m else None


def _scaled_sum(body: str) -> float | None:
    """2,5 milyon, 12 milyon 500 bin. Several numbers in a row need falling scales, otherwise they are not one amount."""
    total, below = 0.0, math.inf
    for m in re.finditer(rf"({_NUM})(?:\s?([^\W\d]+))?", body):
        number = _digits(m.group(1))
        scale = _SCALES[core.fold_key(m.group(2))] if m.group(2) else 1.0
        if number is None or scale >= below or number * scale >= below:
            return None
        total, below = total + number * scale, scale
    return total


def _amounts(texts: list[str]) -> list[_Amount]:
    """Every amount of money in a run of words: 48.500 TL, $4.200, 2,5 milyon TL, €1,299.50.

    A range, a number without a currency and one that can be read in two ways give nothing:
    no figure is better than a wrong one.
    """
    line = " ".join(texts)
    starts = [0, *itertools.accumulate(len(t) + 1 for t in texts)]
    out: list[_Amount] = []
    for m in _AMOUNT.finditer(line):
        sign = next((g for g in m.group(1, 2, 4, 5) if g), None)
        before = line[: m.start()].rstrip()
        value = _scaled_sum(m.group(3))
        if not sign or value is None or _NUMBER_WORD.search(before) or _RANGE_ENDS.search(before) or _RANGE_GOES_ON.match(line, m.end()):
            continue
        end = max(m.end(k) for k in (3, 4, 5))
        first, last = (bisect.bisect_right(starts, at) - 1 for at in (m.start(), end - 1))
        out.append(_Amount(first, last, line[m.start() : end], value, _CURRENCIES[core.fold_key(sign)]))
    return out


_FACES = {"black": "Poppins-Black", "sans": "Poppins-ExtraBold", "regular": "Poppins-Regular", "light": "Poppins-Light", "serif": "PlayfairDisplay-Italic"}


@functools.cache
def _typeface(face: str) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(Path(__file__).with_name("fonts") / f"{_FACES[face]}.ttf"), 200)


@functools.lru_cache(maxsize=4096)
def _borrowed(c: str, face: str) -> bool:
    """Whether the bundled font has no such letter, so that the browser takes it from another font."""
    return not c.isspace() and bytes(_typeface(face).getmask(c)) == bytes(_typeface(face).getmask("\uffff"))


@functools.lru_cache(maxsize=4096)
def _text_w(text: str, face: str, size: float) -> float:
    """Width of one line in px, with 3 % to spare because the browser sets letters a little differently."""
    own = "".join(c for c in text if not _borrowed(c, face))
    return (_typeface(face).getlength(own) / 200 + 1.25 * (len(text) - len(own))) * size * 1.03


def _glue(text: str) -> str:
    """Keep a figure and its unit on one line: 185 m², 2,5 milyon TL, +90 555 000 0000."""
    words = text.split()
    out = words[:1]
    for a, b in itertools.pairwise(words):
        unit = len(b) <= 3 or core.fold_key(_clean(b)) in {*_SCALES, *_CURRENCIES} or re.match(r"\(?\d", b)
        out.append(("\u00a0" if unit and re.search(r"\d", a) else " ") + b)
    return "".join(out)


def _wrap(text: str, face: str, size: float, width: float, cut: bool = False) -> list[str] | None:
    """Lines of about the same length, none wider than `width`. None when a word is too wide and may not be cut."""

    def lines(limit: float) -> list[str] | None:
        out = [""]
        for word in text.split(" "):
            joined = f"{out[-1]} {word}".strip(" ")
            if _text_w(joined, face, size) <= limit:
                out[-1] = joined
                continue
            if out[-1]:
                out.append("")
            while _text_w(word, face, size) > limit and len(word) > 1:
                if not cut:
                    return None
                k = next((k for k in range(len(word) - 1, 1, -1) if _text_w(word[:k], face, size) <= limit), 1)
                out[-1:] = [word[:k], ""]
                word = word[k:]
            out[-1] = word
        return out

    best = lines(width)
    for limit in range(round(width) - 8, 0, -8) if best and not cut else ():
        tighter = lines(limit)
        if not tighter or len(tighter) > len(best):
            break
        best = tighter
    return best


class _Stage(NamedTuple):
    """The one place where a preset shows its panels, one after the other."""

    x: int
    y: int
    w: float
    h: float
    small: int  # the smallest letters that can be read
    unit: float  # 1.0 in a picture that is 1080 px on its short side


def _stage(person: dict, w: int, h: int, max_w: float, top: float, bottom: float) -> _Stage:
    """The free band under the face, or the one above it when that is higher."""
    face_top, face_end = person["face_rows"]
    y0, y1 = max(((max(top, face_end + 4.0), bottom), (top, min(bottom, face_top - 4.0))), key=lambda band: band[1] - band[0])
    # A panel overshoots by 3 % when it pops in, and `_off_faces` wants 12 % and 12 px around it.
    return _Stage(round(w / 2), round((y0 + y1) / 2), max_w / 1.03 - 12, max(0.0, (y1 - y0 - 24) / 1.12), math.ceil(core.min_text_px(w, h)), min(w, h) / 1080)


def _fit_rows(st: _Stage, rows: list[tuple[str, str, float, str]], width: float) -> tuple[list[dict], int] | None:
    """Rows of (text, font, size, colour) as lines and their height, made smaller together until all of the text fits.

    Letters up to a fifth smaller are fine when that saves a line.
    """
    found: list[tuple[int, int, list[dict], int]] = []
    for step in range(25):
        lines: list[dict] = []
        for text, face, size, color in rows:
            px = max(st.small, round(size * st.unit * (1 - 0.04 * step)))
            parts = _wrap(_glue(text), face, px, width, cut=step == 24 and not found)
            if parts is None:
                break
            lines += [{"text": part, "font": face, "size": px, "color": color} for part in parts]
        else:
            tall = round(sum(ln["size"] * 0.96 + 8 for ln in lines) - 4)
            if tall <= st.h:
                found.append((len(lines), step, lines, tall))
        if found and step >= found[0][1] + 5:
            break
    return min(found)[2:] if found else None


def _block(st: _Stage, rows: list[tuple[str, str, float, str]]) -> dict | None:
    """Text on the footage, with a dark glow so that it can be read on a bright picture."""
    fitted = _fit_rows(st, rows, st.w)
    return fitted and {"type": "combo", "lines": [{**ln, "glow": "rgba(0,0,0,0.9)"} for ln in fitted[0]], "maxWidth": round(st.w + 12), "h": fitted[1]}


def _fact(st: _Stage, label: str, value: str) -> dict | None:
    return _block(st, [*([(label, "sans", 44, "#e2e8f0")] if label else []), (value, "black", 150, "#ffffff")])


def _title(st: _Stage, text: str) -> dict | None:
    """The headline in 3D letters that fly in, on as many lines as it needs. They end up 6 % larger than their size."""
    fitted = _fit_rows(st, [(text, "black", 104, "#ffffff")], st.w / 1.06)
    if not fitted:
        return None
    lines, tall = fitted
    return {
        "type": "text3d",
        "mode": "flythrough",
        "words": [{"text": ln["text"], "color": ln["color"]} for ln in lines],
        "size": lines[0]["size"],
        "extrude": max(3, round(12 * st.unit)),
        "perspective": 920,
        "h": tall,
    }


def _rows(st: _Stage, rows: list[tuple[str, str]], sizes: list[tuple[str, float, str]], cta: bool = False) -> dict | None:
    """Rows of (text, icon) as pills, or as plain text where pills of their fixed size do not fit."""
    if len(rows) > 4:
        return None
    tall = 82 * len(rows) - 14
    if st.small > 34 or tall > st.h or any(_text_w(text, "sans", 34) + 97 > st.w for text, _ in rows):
        return _block(st, [(text if cta else f"• {text}", *size) for (text, _), size in zip(rows, sizes, strict=True)])
    if len(rows) == 1:
        return {"type": "pill", "text": rows[0][0], "icon": rows[0][1], "h": tall}
    return {"type": "pills", "items": [{"text": text, "icon": icon, **({"cta": True} if cta and not k else {})} for k, (text, icon) in enumerate(rows)], "h": tall}


def _pages(items: list, build: Callable[[list], dict | None]) -> list[dict | None]:
    """As many items on one panel as fit, the rest on the next ones."""
    out, page = [], items[:1]
    for item in items[1:]:
        if build([*page, item]):
            page = [*page, item]
        else:
            out.append(build(page))
            page = [item]
    return [*out, build(page)] if page else []


class _Panel(NamedTuple):
    name: str  # the line of the brief it shows; empty for something that was said
    el: dict | None  # None when it does not fit the stage
    main: bool = False  # goes first when time is short, and may then be shown more briefly
    word: int | None = None  # the word it belongs to


def _shown_s(p: _Panel) -> tuple[float, float]:
    """The shortest time in which a panel can be read, and a comfortable one."""
    el = p.el or {}
    parts = [el, *(x for key in ("lines", "words", "items", "messages", "bars", "strips") for x in el.get(key, []))]
    letters = sum(len(str(x.get(key) or "")) for x in parts for key in ("text", "headline", "accent", "query", "value", "suffix", "user", "label", "caption"))
    return max(0.6, 0.25 + letters / 30), max(1.0, 0.5 + letters / 20)


def _sequence(panels: list[_Panel], closing: _Panel | None, st: _Stage, duration: float, words: list[dict], notes: list[str]) -> list[dict]:
    """Show the panels one after the other in one place, each long enough to be read.

    A panel that belongs to a word starts with it, the closing ends with the clip, and the others
    share the time in between, in their order. What is written in the brief goes before what is only
    said, and what finds no room is named in `notes`.
    """
    gap, cap = 0.04, 3.0 if words else 4.0
    every = [p for p in (*panels, closing) if p and p.el]
    last = len(every) - 1 if closing and closing.el else None
    times = [_shown_s(p) for p in every]
    slots: list[tuple[float, list[int]]] = [(0.0, [])]
    end = duration - (times[last][0] + gap if last is not None else 0.0)
    free = [k for k, p in enumerate(every) if p.word is None and k != last]
    for k in sorted((k for k, p in enumerate(every) if p.word is not None), key=lambda k: every[k].word or 0):
        at, (before, inside) = max(0.0, words[every[k].word or 0]["t0"] - 0.05), slots[-1]
        if end - at >= times[k][0] + gap and (not inside or at - before >= times[inside[0]][0] + gap):
            slots.append((at, [k]))
        elif every[k].name:
            free.append(k)
    timed = {inside[0] for _, inside in slots[1:]}
    if last is not None:
        slots[-1][1].append(last)
    ends = [*(at for at, _ in slots[1:]), duration]
    left = []
    for k in sorted(free, key=lambda k: (not every[k].main, k)):
        for pace in (1, 0) if every[k].main else (1,):
            slot = next((s for s, b in zip(slots, ends, strict=True) if sum(times[j][pace] + gap for j in [*s[1], k]) <= b - s[0]), None)
            if slot:
                slot[1].append(k)
                break
        else:
            left.append(every[k].name)
    spoken = [p for p in every if not p.name]
    if left and spoken:
        return _sequence([p for p in panels if p is not spoken[-1]], closing, st, duration, words, notes)
    large = [p.name for p in (*panels, closing) if p and not p.el and p.name]
    if large:
        notes.append(f"These lines of the brief do not fit a picture of this size and are not in the video: {', '.join(dict.fromkeys(large))}. Use fewer words, or a larger size such as 1080x1920.")
    if left:
        notes.append(f"The clip is too short for these lines of the brief, so they are not in the video: {', '.join(dict.fromkeys(left))}. Make it longer, or remove lines you do not need.")
    out: list[dict] = []
    for (a, inside), b in zip(slots, ends, strict=True):
        if not inside:
            continue
        inside.sort(key=lambda k: (k not in timed, k))
        short, long = (sum(times[k][pace] for k in inside) for pace in (0, 1))
        ease = (b - a - gap * len(inside) - short) / (long - short)
        lengths = [min(max(cap, times[k][1]), times[k][0] + (times[k][1] - times[k][0]) * ease) for k in inside]
        pause = (b - a - sum(lengths)) / max(1, len(inside) - (last in inside))
        t = a
        for k, length in zip(inside, lengths, strict=True):
            t = b - length if k == last else t
            out.append(_timed(every[k], st, len(out), t, t + length, k in timed))
            t += length + pause
    return out


def _timed(p: _Panel, st: _Stage, n: int, t_in: float, t_out: float, synced: bool) -> dict:
    """The element of a panel in its window. Messages and pills come in one by one during the first half."""
    el = {"id": f"fact{n}", "layer": "front", "x": st.x, "y": st.y, "preset": "popIn", **(p.el or {}), "t_in": round(t_in, 3), "t_out": round(t_out, 3)}
    for key in ("lines", "words", "items", "messages"):
        if key in el:
            step = 0.1 if key in ("lines", "words") else (t_out - t_in) * 0.5 / len(el[key])
            el[key] = [{**x, "t": round(t_in + i * step, 3)} for i, x in enumerate(el[key])]
    return {**el, "sync": p.word} if synced else el


_LABELS = {"price": ("Price", "Fiyat"), "area": ("Area", "Alan"), "rooms": ("Layout", "Oda"), "location": ("Location", "Konum"), "floor": ("Floor", "Kat")}
_ENGLISH = {"the", "and", "of", "with", "for", "your", "our", "you", "is", "to", "in", "from", "near"}


def _in_turkish(direction: dict, words: list[dict]) -> bool:
    """The language of the few words the presets add. The brief says it, or its text shows it, or the speech does.

    Places and names are left out of the text: a Turkish street does not make a listing Turkish.
    """
    if direction.get("language"):
        return direction["language"] == "tr"
    lines = [direction.get(k) or "" for k in ("headline", "price", "target", "cta")] + (direction.get("features") or [])
    texts = " ".join(map(str, [*lines, *(c.get("label", "") for c in direction.get("callouts") or [])])).split()
    keys = {core.fold_key(_clean(t)) for t in texts}
    hits = sum(bool(TR_LETTERS & set(t)) or core.tr_lower(_clean(t)) in TR_MARKERS | TR_COMMON for t in texts)
    return not keys & _ENGLISH and (hits >= 2 or is_turkish(words))


def _caps(text: str, tr: bool) -> str:
    """Capitals by the rules of the language: İSTANBUL İÇİNDE. A word with Turkish letters follows them in any text."""
    return " ".join(upper(t, tr or bool(set("ığşİĞŞ") & set(t))) for t in text.split(" "))


def _key_name(direction: dict, field: str) -> str:
    """The key of a field as the person wrote it in the brief."""
    return (direction.get("keys") or {}).get(field) or {"cta": "CTA"}.get(field, field.capitalize())


def _closing(st: _Stage, direction: dict) -> _Panel | None:
    """What to do and whom to call, at the end of the clip: on one row when it fits, the phone number is never cut."""
    parts = [(str(direction[k]).strip(), "phone" if k == "phone" else "spark") for k in ("cta", "agent", "phone") if str(direction.get(k) or "").strip()]
    if not parts:
        return None
    phone, head = [p for p in parts if p[1] == "phone"], [p for p in parts if p[1] != "phone"]

    def one(rows: list[tuple[str, str]]) -> list[tuple[str, str]]:
        return [(" · ".join(text for text, _ in rows), rows[-1][1])] if rows else []

    choices = (one(parts), one(head) + phone, parts)
    rows = next((c for c in choices if all(_text_w(text, "sans", 34) + 97 <= st.w for text, _ in c)), parts)
    sizes = [("black", 88, "#7dd3fc") if icon == "phone" else ("sans", 44 if k else 64, "#ffffff") for k, (_, icon) in enumerate(rows)]
    el = _rows(st, rows, sizes, cta=True)
    return _Panel(", ".join(_key_name(direction, k) for k in ("cta", "agent", "phone") if direction.get(k)), el and {"id": "cta_pill", **el})


def _widget(st: _Stage, kind: str, wide: float, tall: float, **data: object) -> dict | None:
    """An ad widget. Its letters have one size, so it only goes where that can be read and the panel fits."""
    if wide > st.w or tall > st.h or st.small > 32:
        return None
    return {"type": "ad_widget", "widget": kind, "w": round(max(wide, min(420, st.w))), "h": round(tall), **data}


def _counter(st: _Stage, label: str, value: str) -> dict | None:
    """A figure that counts up and ends exactly as it was written. Only its first group of digits moves."""
    if len(re.findall(_NUM, value)) != 1:
        return None
    digits = re.search(r"[1-9]\d*|\d", value)
    a = digits.start()
    b = a + (len(digits.group()) % 3 or 3)
    wide = max(_text_w(label, "sans", 32), _text_w(value, "black", 66)) + 51
    return _widget(st, "balance", wide, 278, headline=label, target=int(value[a:b]), prefix=value[:a], suffix=value[b:])


def _search(st: _Stage, label: str, query: str) -> dict | None:
    bar = _widget(st, "searchbar", _text_w(f"{query}|", "sans", 34) + 150, 131, query=query)
    return bar or (_fact(st, label, f"“{query}”") if label else None)


def _clock(st: _Stage, label: str, value: str) -> dict | None:
    wide = 170 + max(_text_w(label, "sans", 32), _text_w(value, "black", 44))
    return _widget(st, "clock", wide, 165, headline=label, value=value) or _fact(st, label, value)


def _chart(st: _Stage, title: str, bars: list[dict]) -> dict | None:
    column = max(60.0, *(_text_w(b["label"], "sans", 32) for b in bars))
    wide = max(_text_w(title, "sans", 34), len(bars) * (column + 18) - 18) + 51
    return _widget(st, "bar_chart", wide, 265, headline=title or "\u00a0", bars=bars)


def _bars(chart: dict, notes: list[str]) -> list[dict]:
    """The bars of a chart with their values as numbers. One value that is not a number would make the others wrong."""
    out = []
    for bar in chart["bars"]:
        figure = re.fullmatch(rf"[^\d-]*({_SCALED}(?:\s{_SCALED})*)\D*", str(bar["value"]), re.IGNORECASE)
        value = _scaled_sum(figure.group(1)) if figure else None
        if value is None:
            notes.append(f"The chart is not in the video: its value {str(bar['value'])!r} is not a number. Write it like 1200, 12,5 or 2.5M.")
            return []
        out.append({"label": str(bar["label"]), "value": value})
    return out


def _bubbles(st: _Stage, kind: str, items: list[dict]) -> dict | None:
    """A chat or a list of comments, with room for every line of every message."""
    wide = min(680.0, st.w)
    room, lead = (0.85 * (wide - 51) - 44, 28) if kind == "chat" else (wide - 89, 30)
    tall = 39.0
    for item in items:
        lines = _wrap(item["text"], "sans" if kind == "chat" else "regular", 32, room)
        user = _wrap(item["user"], "sans", 32, room) if item.get("user") else []
        if lines is None or user is None:
            return None
        tall += lead + 48 * (len(lines) + len(user)) + 12
    return _widget(st, kind, wide, tall, **{"messages" if kind == "chat" else "items": items})


def _extract_property_cards(words: list[dict], direction: dict) -> list[dict]:
    """Extract property orbit cards from direction brief, spoken script, or neutral non-fabricated fallback."""
    explicit = direction.get("cards")
    if isinstance(explicit, list):
        clean = [c for c in explicit if isinstance(c, dict) and str(c.get("title", "")).strip()]
        if clean:
            return clean[:4]

    cards: list[dict] = []
    if direction.get("price"):
        cards.append({"title": "Price", "value": str(direction["price"]).strip()[:24], "badge": "Listing"})
    if direction.get("area"):
        cards.append({"title": "Area", "value": str(direction["area"]).strip()[:24], "badge": "Space"})
    if direction.get("rooms"):
        cards.append({"title": "Layout", "value": str(direction["rooms"]).strip()[:24], "badge": "Plan"})
    if direction.get("location"):
        cards.append({"title": "Location", "value": str(direction["location"]).strip()[:24], "badge": "District"})
    if direction.get("floor") and len(cards) < 4:
        cards.append({"title": "Floor", "value": str(direction["floor"]).strip()[:24], "badge": "Level"})
    for feat in direction.get("features") or []:
        if len(cards) >= 4:
            break
        f_txt = str(feat).strip()[:24]
        if f_txt:
            cards.append({"title": f_txt, "value": "Included", "badge": "Feature"})

    if len(cards) < 3 and words:
        spoken = " ".join(_bare(wd.get("w", "")) for wd in words)
        existing_titles = {c["title"] for c in cards}
        if "Layout" not in existing_titles:
            m_room = re.search(r"\b([1-9]\+[0-2]|\d{1,2}\s*(?:bed(?:room)?s?|br|oda))\b", spoken, re.IGNORECASE)
            if m_room:
                cards.append({"title": "Layout", "value": m_room.group(1)[:24], "badge": "Rooms"})
        if "Area" not in existing_titles and len(cards) < 4:
            m_area = re.search(r"\b(\d{2,5}(?:[.,]\d+)?\s*(?:m2|m²|metrekare|sq\s?ft|sqft))\b", spoken, re.IGNORECASE)
            if m_area:
                cards.append({"title": "Area", "value": m_area.group(1)[:24], "badge": "Size"})
        if "Price" not in existing_titles and len(cards) < 4:
            m_price = re.search(
                r"([$€₺]\s?\d[\d.,]*\s*(?:[kKmMbB]|milyon|million|bin)?|\d[\d.,]*\s*(?:milyon\s*(?:tl|lira|dolar|euro)|million|tl|lira|usd|eur))\b",
                spoken,
                re.IGNORECASE,
            )
            if m_price:
                cards.append({"title": "Price", "value": m_price.group(1).strip()[:24], "badge": "Listing"})

    neutral = [
        {"title": "Property", "value": "Tour", "badge": "Overview"},
        {"title": "Spaces", "value": "Walkthrough", "badge": "Interior"},
    ]
    for item in neutral:
        if len(cards) >= 2:
            break
        cards.append(item)
    return cards[:4]


_WIDGETS = {
    "balance": ("target", "Target: $48,500"),
    "searchbar": ("search", "Search: best bakery near me"),
    "clock": ("clock", "Clock: Delivery = 30 min"),
    "bar_chart": ("chart", "Chart: Orders | Jan=120 | Feb=240"),
    "chat": ("chat", "Chat: Are you open on Sunday? | Yes, from nine to five"),
    "comments": ("comments", "Comments: @ayse: Best bread in town | @mert: I come every day"),
}


def _ad_pro(
    words: list[dict],
    duration: float,
    person: dict,
    w: int,
    h: int,
    max_w: float,
    lim_y0: float,
    lim_y1: float,
    direction: dict,
    notes: list[str],
) -> list[dict]:
    """Social ad: a 3D title, then the facts of the brief and the amounts that are said, one panel at a time, over captions."""
    tr = _in_turkish(direction, words)
    captions = _basic_captions(words, duration, person, w, h, max_w, lim_y0, lim_y1, 3)
    cap_px = max((c["size"] for c in captions), default=0)
    for c in captions:
        c["y"] = round(lim_y1 - cap_px)
    st = _stage(person, w, h, max_w, lim_y0, lim_y1 - cap_px - max(36, cap_px * 0.72 + 2) if captions else lim_y1)
    said = [a for a in _amounts([str(x["w"]) for x in words]) if not any(x.get("unsure") for x in words[a.first : a.last + 1])]

    def when_said(value: str) -> int | None:
        """The word at which an amount of the brief is spoken. It is shown then, and only once."""
        own = [(a.value, a.currency) for a in _amounts(value.split())][:1]
        same = [a for a in said if [(a.value, a.currency)] == own]
        said[:] = [a for a in said if a not in same]
        return same[0].first if same else None

    asked = [k for k in direction.get("widgets") or [] if k in _WIDGETS]
    given = {k: str(direction[k]).strip() for k in ("headline", "price", "target", "search") if str(direction.get(k) or "").strip()}
    panels: list[_Panel] = []

    def add(field: str, *els: dict | None, main: bool = False, word: int | None = None) -> None:
        panels.extend(_Panel(_key_name(direction, field), el, main, word) for el in els)

    if "headline" in given:
        add("headline", _title(st, given["headline"]), main=True)
    if "price" in given:
        label, count = _LABELS["price"][tr], "balance" in asked and "target" not in given
        add("price", (count and _counter(st, label, given["price"])) or _fact(st, label, given["price"]), main=True, word=when_said(given["price"]))
    if "target" in given:
        label = _key_name(direction, "target")
        label = _caps(label[:1], tr) + label[1:]
        add("target", _counter(st, label, given["target"]) or _fact(st, label, given["target"]), main=True, word=when_said(given["target"]))
    question = next((s for s in _sentences(words) if words[s[-1]]["w"].endswith("?") and not any(words[i].get("unsure") for i in s)), None)
    for kind in dict.fromkeys([*asked, *_WIDGETS]):
        field, example = _WIDGETS[kind]
        data = direction.get(field)
        if kind == "searchbar" and "search" in given:
            add(field, _search(st, _key_name(direction, field), given["search"]))
        elif kind == "searchbar" and question:
            panels.append(_Panel("", _search(st, "", " ".join(words[i]["w"] for i in question)), word=question[0]))
        elif kind == "clock" and data:
            add(field, _clock(st, str(data["headline"]), str(data["value"])))
        elif kind == "bar_chart" and data:
            bars = _bars(data, notes)
            if bars:
                add(field, _chart(st, str(data["headline"]), bars))
        elif kind in ("chat", "comments") and data:
            add(field, *_pages(data, lambda page, kind=kind: _bubbles(st, kind, page)))
        elif kind in asked and not (given.keys() & {"price", "target"} if kind == "balance" else data):
            notes.append(f"The brief asks for the widget {kind} but has no data for it, so it is not in the video. Add a line such as: {example}")
    facts = [("features", str(x), "check") for x in direction.get("features") or []]
    facts += [("cards", f"{c['title']}: {c['value']}" if c.get("value") else str(c["title"]), "check") for c in direction.get("cards") or []]
    facts += [(k, f"{_LABELS[k][tr]}: {direction[k]}", "home") for k in ("area", "rooms", "floor", "location") if direction.get(k)]
    for page in range(0, len(facts), 4):
        part = facts[page : page + 4]
        names = ", ".join(dict.fromkeys(_key_name(direction, field) for field, _, _ in part))
        for el in _pages([(text, icon) for _, text, icon in part], lambda rows: _rows(st, rows, [("sans", 56, "#ffffff")] * len(rows))):
            panels.append(_Panel(names, el))
    panels += [_Panel("", _fact(st, "", a.text), word=a.first) for a in said]

    elements = _sequence(panels, _closing(st, direction), st, duration, words, notes)
    until = min([3, *(a.first for a in _amounts([str(x["w"]) for x in words])), *(i for i, x in enumerate(words) if x.get("unsure"))])
    opening = _fit_rows(st._replace(h=110 * st.unit), [(_caps(" ".join(_bare(x["w"]) for x in words[:until]), tr), "black", 108, "#ffffff")], max_w / 1.09 - 12)
    if words[:until] and "headline" not in given and opening and duration >= 0.6:
        t_in = round(max(0.0, words[0]["t0"] - 0.05), 3)
        lines, tall = opening
        elements.insert(0, {
            "id": "t3d_open",
            "type": "text3d",
            "layer": "back",
            "mode": "flythrough",
            "x": st.x,
            "y": round(max(lim_y0 + tall / 2 + 8, min(person["head_top"] + 45, person["face_rows"][1] - 20))),
            "size": lines[0]["size"],
            "extrude": max(3, round(12 * st.unit)),
            "perspective": 920,
            "words": [{"text": ln["text"], "t": words[0]["t0"], "color": ln["color"]} for ln in lines],
            "t_in": t_in,
            "t_out": round(min(duration, t_in + 1.5), 3),
            "preset": "popIn",
            "sync": 0,
        })
    return elements + captions


def _realtor_3d(
    words: list[dict],
    duration: float,
    person: dict,
    w: int,
    h: int,
    max_w: float,
    lim_y0: float,
    lim_y1: float,
    direction: dict,
) -> list[dict]:
    """Spatial 3D property showcase: frosted orbital ribbon + data-driven orbit cards + room pills."""
    elements: list[dict] = []
    x_mid = round(w / 2)
    face_end = person["face_rows"][1]
    rib_r = max(48, min(round(0.28 * w), round(max_w / (2.35 * 1.12) - 6)))
    rib_h = min(460, max(120, round((lim_y1 - lim_y0) * 0.40)))
    rib_y = round(max(lim_y0 + rib_h * 0.52 + 12, min(lim_y1 - rib_h * 0.52 - 20, face_end + 190)))
    rib_words = " ".join(_bare(x["w"]) for x in words[:6]) if words else ""
    rib_text = (direction.get("headline") or rib_words or "ARCHITECTURAL TOUR").upper()[:36]
    elements.append({
        "id": "rib0",
        "type": "ribbon3d",
        "layer": "both",
        "text": rib_text,
        "x": x_mid,
        "y": rib_y,
        "radius": rib_r,
        "h": rib_h,
        "turns": 1.15,
        "speed": 0.25,
        "tint": "rgba(56,189,248,0.28)",
        "t_in": 0.0,
        "t_out": round(duration, 3),
        "preset": "draw",
        "dur_in": 0.25,
    })

    t_ring_end = round(min(duration, 1.45 if duration >= 2.2 else max(0.65, duration * 0.45)), 3)
    ring_words: list[dict] = []
    if words:
        ring_words = [{"text": _bare(wd["w"]).upper(), "t": wd["t0"]} for wd in words[:4]]
    elif direction.get("headline"):
        tokens = [tok.upper() for tok in str(direction["headline"]).split()[:4] if tok.strip()]
        ring_words = [{"text": tok, "t": round(min(0.4, k * 0.12), 3)} for k, tok in enumerate(tokens)]
    else:
        ring_words = [{"text": tok, "t": round(k * 0.12, 3)} for k, tok in enumerate(["PROPERTY", "TOUR"])]

    emit_ring = bool(ring_words and duration >= 1.8 and t_ring_end >= 0.5)
    if emit_ring:
        ring_el: dict = {
            "id": "t3d_ring",
            "type": "text3d",
            "layer": "both",
            "mode": "ring",
            "x": round(person["cx"]),
            "y": round(max(lim_y0 + 56, min(lim_y1 - 80, face_end + 25))),
            "radius": max(56, min(round(0.28 * w), round(max_w / (2.3 * 1.12) - 8))),
            "tilt": 16,
            "spin": 0.65,
            "size": max(18, min(40, round(w * 0.042))),
            "extrude": 6,
            "front_below": face_end,
            "words": ring_words,
            "t_in": 0.0,
            "t_out": t_ring_end,
            "preset": "slideUp",
        }
        if words:
            ring_el["sync"] = 0
        elements.append(ring_el)

    cw = min(220, round(max_w * 0.30))
    orb_h = min(188, max(88, round((lim_y1 - lim_y0) * 0.24)))
    orb_r = max(48, min(round(0.24 * w), round((max_w / 1.12 - cw) / 2 - 12)))
    orb_pad_y = round(orb_r * 0.22 + orb_h * 0.56)
    orb_y = round(max(lim_y0 + orb_pad_y, min(lim_y1 - orb_pad_y - (52 if words else 0), max(face_end + round(0.08 * h), rib_y + round(0.04 * h)))))
    cards = _extract_property_cards(words, direction)
    orb_in = round(min(t_ring_end, max(0.2, duration - 0.6)), 3) if emit_ring else 0.0
    if duration - orb_in >= 0.25:
        elements.append({
            "id": "orb0",
            "type": "orbit_cards",
            "layer": "both",
            "x": x_mid,
            "y": orb_y,
            "w": cw,
            "h": orb_h,
            "radius": orb_r,
            "tilt": 0.22,
            "speed": 0.55,
            "cards": cards,
            "t_in": orb_in,
            "t_out": round(duration, 3),
            "preset": "popIn",
        })

    cta_parts = [str(p).strip() for p in (direction.get("cta"), direction.get("agent"), direction.get("phone")) if p and str(p).strip()]
    cta_in = round(max(orb_in, duration - min(1.6, duration * 0.28)), 3) if (cta_parts and duration >= 2.2) else round(duration, 3)

    # Place one pill at a time in the top safe band so max concurrent graphics stays <= 4.
    pill_y = round(lim_y0 + 46)
    callouts = [c for c in (direction.get("callouts") or []) if isinstance(c, dict) and str(c.get("label", "")).strip()]
    for idx, co in enumerate(callouts):
        t_start = max(orb_in, float(co["t"]))
        if t_start >= cta_in - 0.45:
            break
        next_t = float(callouts[idx + 1]["t"]) if idx + 1 < len(callouts) else cta_in
        t_end = round(min(cta_in - 0.05, next_t - 0.05, t_start + 2.2), 3)
        if t_end - t_start < 0.45:
            continue
        elements.append({
            "id": f"room_{idx}",
            "type": "pill",
            "layer": "front",
            "text": str(co["label"]).strip()[:36],
            "icon": "home",
            "x": x_mid,
            "y": pill_y,
            "t_in": round(t_start, 3),
            "t_out": t_end,
            "preset": "slideUp",
        })

    if cta_parts and duration >= 2.2 and round(duration, 3) - cta_in >= 0.45:
        phone_val = str(direction.get("phone") or "").strip()
        head_parts = [str(p).strip() for p in (direction.get("cta"), direction.get("agent")) if p and str(p).strip()]
        if phone_val:
            head_txt = " · ".join(head_parts)
            if head_txt and len(head_txt) + 3 + len(phone_val) <= 58:
                cta_text = f"{head_txt} · {phone_val}"
            elif head_txt and (58 - len(phone_val) - 3) >= 6:
                avail = 58 - len(phone_val) - 3
                cta_text = f"{head_txt[:avail].rstrip()} · {phone_val}"
            else:
                cta_text = phone_val[:58]
        else:
            cta_text = " · ".join(cta_parts)[:58]
        elements.append({
            "id": "cta_pill",
            "type": "pill",
            "layer": "front",
            "text": cta_text,
            "icon": "phone" if direction.get("phone") else "spark",
            "x": x_mid,
            "y": pill_y,
            "t_in": cta_in,
            "t_out": round(duration, 3),
            "preset": "popIn",
        })

    for c in _basic_captions(words, duration, person, w, h, max_w, lim_y0, lim_y1, 2):
        c["y"] = round(lim_y1 - c["size"] * 1.1)
        elements.append(c)
    return elements


def _vox_collage(
    words: list[dict],
    duration: float,
    person: dict,
    w: int,
    h: int,
    max_w: float,
    lim_y0: float,
    lim_y1: float,
    direction: dict,
) -> list[dict]:
    """Editorial paper collage scene (`back`) behind subject cutout + readable captions."""
    x_mid = round(w / 2)
    col_w = round(min(740, max_w / 1.12 - 12))
    col_h = round(min(310, max(260, (lim_y1 - lim_y0) * 0.30)))
    col_y = round(max(person["face_rows"][1] + col_h * 0.56 + 16, min(lim_y1 - col_h * 0.56 - 95, lim_y1 - 310)))
    toks = [_bare(wd["w"]) for wd in words]
    headline = direction.get("headline") or (" ".join(toks[:3]).upper() if toks else "WHY THIS HAPPENS")
    accent = " ".join(toks[3:6]) if len(toks) > 3 else "Evidence first"
    strips = [
        {"label": toks[0].upper() if toks else "FACT 01", "caption": "Primary record"},
        {"label": toks[min(2, len(toks) - 1)].upper() if toks else "FRAME", "caption": "Verified source"},
    ]
    elements: list[dict] = [
        {
            "id": "col0",
            "type": "collage_scene",
            "layer": "back",
            "x": x_mid,
            "y": col_y,
            "w": col_w,
            "h": col_h,
            "headline": headline[:28],
            "accent": accent[:24],
            "strips": strips,
            "t_in": 0.0,
            "t_out": round(duration, 3),
            "preset": "popIn",
        }
    ]
    for c in _basic_captions(words, duration, person, w, h, max_w, lim_y0, lim_y1, 3):
        c["y"] = round(lim_y1 - 48)
        elements.append(c)
    return elements


def _podcast_16x9(
    words: list[dict],
    duration: float,
    person: dict,
    w: int,
    h: int,
    max_w: float,
    lim_y0: float,
    lim_y1: float,
    direction: dict,
    card: dict | None = None,
) -> list[dict]:
    """16:9 wide editorial podcast/interview preset inside 16:9 safe margins."""
    x_mid = round(w / 2)
    bar_w = round(min(1680, max_w / 1.12 - 12))
    bar_h = 152
    bar_y = round(lim_y1 - bar_h / 2 - 18)
    speaker = direction.get("speaker") or (card.get("name") if isinstance(card, dict) else None) or "Featured Speaker"
    role = direction.get("role") or (card.get("handle") if isinstance(card, dict) else None) or "Studio Session"
    quote = direction.get("headline") or (" ".join(_bare(wd["w"]) for wd in words[:7]) if words else "Keep every claim tied to evidence.")
    elements: list[dict] = [
        {
            "id": "pod0",
            "type": "podcast_frame",
            "layer": "front",
            "x": x_mid,
            "y": bar_y,
            "w": bar_w,
            "h": bar_h,
            "tag": "ON AIR",
            "speaker": speaker[:36],
            "role": role[:36],
            "quote": quote[:64],
            "bars": 12,
            "t_in": 0.0,
            "t_out": round(duration, 3),
            "preset": "popIn",
        }
    ]
    cap_lim_y1 = max(lim_y0 + 120, bar_y - bar_h / 2 - 16)
    for c in _basic_captions(words, duration, person, w, h, max_w, lim_y0, cap_lim_y1, 4, cap_font_px=42):
        c["y"] = round(min(c["y"], cap_lim_y1 - 32))
        elements.append(c)
    return elements


def make_plan(
    words: list[dict],
    n_frames: int,
    fps: float,
    size: tuple[int, int],
    person: dict,
    profile: dict,
    cuts: list[float] | None = None,
    faces: list | None = None,
    direction: dict | None = None,
    explicit: dict | None = None,
) -> dict:
    """Build the full motion plan for one clip.

    `explicit` holds choices given as command flags (`format`, `transition`). They win over the
    brief (`direction`), which wins over the profile.
    """
    w, h = size
    cx, cy = w / 2, h / 2
    explicit = {k: v for k, v in (explicit or {}).items() if v}
    dir_cfg = {**(direction or profile.get("direction") or {}), **explicit}
    fmt_name = dir_cfg.get("format") or profile.get("format", "story")
    if fmt_name not in FORMATS:
        fmt_name = "story"
    fmt = FORMATS[fmt_name]
    warnings: list[str] = []
    words_max = min(profile.get("captions", {}).get("words_max", 4), fmt["words_max"])
    margin = (round(0.05 * w), round(0.05 * h), w - round(0.05 * w), h - round(0.05 * h))
    safe, _ = core.effective_safe(list(margin), w, h)
    duration = n_frames / fps

    kinetic = fmt.get("style") == "kinetic"
    kws = (
        pick_keywords(words, fmt["keyword_gap_s"], threshold=3.0)
        if kinetic
        else (pick_keywords(words, fmt["keyword_gap_s"]) if fmt["behind_head"] else [])
    )
    push: list[list] = [[0, 1.0]]
    opening = bool(fmt.get("opening")) and (not kws or words[kws[0]]["t0"] > 0.6)
    if opening:
        push = [[0, 1.12], [0.45, 1.0, "outExpo"]]
    shake, sfx, kw_times = [], [], []
    for n, i in enumerate(kws):
        t = round(max(0.0, words[i]["t0"] - 0.05), 3)
        nxt = words[kws[n + 1]]["t0"] - 0.1 if n + 1 < len(kws) else duration
        t_out = round(min(t + 1.3, nxt, duration), 3)
        kw_times.append((i, t, t_out))
        if fmt["zoom"] > 1.0:
            t_top = round(t + fmt["zoom_in_s"], 3)
            ease = "outExpo" if fmt["zoom_in_s"] <= 0.15 else "outCubic"
            push += [[t, 1.0], [t_top, fmt["zoom"], ease], [round(t_out - 0.1, 3), fmt["zoom"]], [round(min(t_out + 0.2, duration), 3), 1.0, "inOutCubic"]]
            shake.append({"t": t_top, "amp": 3, "decay": 8})
        sfx.append({"kind": "pop", "t": t})
    camera: dict = {"overscan": OVERSCAN, "zoom": push, "shake": shake}

    punch = bool(cuts) and fmt["punch"] > 1.0
    side = corner_side(person, w, h)
    face_x: list[list] = []
    face_y: list[list] = []
    if punch or side:
        fx, fy = person["cx"], person["probe"]
        zs, px, py = [], [], []
        for f in range(n_frames):
            t = f / fps
            k = sum(c <= t + 1e-9 for c in cuts) if punch else 0
            zf = (fmt["punch"] if k % 2 else 1.0) * core.keyed(push, t, 1.0)
            gain = 1 - 1 / (zf * OVERSCAN)
            if side:
                x = side * max(0.0, cx * gain - CORNER_KEEP)
                y = min(0.0, CORNER_KEEP - cy * gain)
            else:
                x, y = (fx - cx) * gain, (fy - cy) * gain
            zs.append([round(t, 4), round(zf, 5)])
            px.append([round(t, 4), round(x, 3)])
            py.append([round(t, 4), round(y, 3)])
            face_x.append([round(t, 4), round((fx - cx) * gain, 3) if punch else 0.0])
            face_y.append([round(t, 4), round((fy - cy) * gain, 3) if punch else 0.0])
        camera.update(zoom=zs, panx=px, pany=py)

    params = [core.camera_params(camera, f / fps) for f in range(n_frames)]
    zmax = max(q[0] for q in params)
    panx = max(abs(q[1]) for q in params)
    pany = max(abs(q[2]) for q in params)
    near_x, near_y = panx, pany
    if side and face_x:
        was = [core.camera_params({**camera, "panx": face_x, "pany": face_y}, f / fps) for f in range(n_frames)]
        near_x, near_y = max(abs(q[1]) for q in was), max(abs(q[2]) for q in was)

    lim_x0 = round(cx + near_x - (cx - safe[0]) / zmax + 14)
    lim_x1 = round(cx - near_x + (safe[2] - cx) / zmax - 14)
    lim_y0 = round(cy + near_y - (cy - safe[1]) / zmax + 12)
    lim_y1 = round(cy - near_y + (safe[3] - cy) / zmax - 12)
    max_w = max(240.0, float(lim_x1 - lim_x0))

    look = fmt.get("look")
    if look == "luxe":
        def lvl(row: float, t0: float, t1: float) -> float:
            sub = [core.camera_params(camera, f / fps) for f in range(max(0, math.floor(t0 * fps)), min(n_frames, math.ceil(t1 * fps)))]
            if not sub:
                return row
            return row
        elements = _luxe(words, duration, person, w, h, max_w, lim_y0, lim_y1, faces=faces, fps=fps, level=lvl if side else None, cuts=cuts)
    elif look == "ad_pro":
        elements = _ad_pro(words, duration, person, w, h, max_w, lim_y0, lim_y1, dir_cfg, warnings)
    elif look == "realtor_3d":
        elements = _realtor_3d(words, duration, person, w, h, max_w, lim_y0, lim_y1, dir_cfg)
    elif look == "vox_collage":
        elements = _vox_collage(words, duration, person, w, h, max_w, lim_y0, lim_y1, dir_cfg)
    elif look == "podcast_16x9":
        elements = _podcast_16x9(words, duration, person, w, h, max_w, lim_y0, lim_y1, dir_cfg, profile.get("person_card"))
    elif kinetic:
        elements = _kinetic(words, duration, person, w, h, max_w, lim_y0, profile)
    else:
        elements = []
        for idx, (wi, t, t_out) in enumerate(kw_times):
            kw_text = _face(words[wi]["w"]).upper()
            kw_w = round(max_w * 0.88)
            kw_size = min(
                round(0.16 * min(w, h)),
                max(math.ceil(core.min_text_px(w, h) * 1.5), math.floor(kw_w / max(1.0, len(kw_text) * 0.84))),
            )
            kw_y = round(min(lim_y1 - kw_size * 0.65, max(lim_y0 + kw_size * 0.65, person["head_top"] + 40)))
            elements.append({"id": f"kw{idx}", "type": "word", "layer": "back", "text": kw_text, "x": round(cx), "y": kw_y, "size": kw_size, "maxWidth": kw_w, "gradient": PALETTE[idx % len(PALETTE)], "t_in": t, "t_out": t_out, "preset": "popIn", "sync": wi})
        elements.extend(_basic_captions(words, duration, person, w, h, max_w, lim_y0, lim_y1, words_max))

    if faces and look != "luxe":
        chest_span = max(math.ceil(core.min_text_px(w, h) * 1.4), round(0.045 * min(w, h)))
        _off_faces(elements, faces, fps, lim_y0, lim_y1, chest_span, face_rows=person["face_rows"])
        # Prevent lead captions from landing on top of shifted ad_widget or collage_scene panels
        panels = [e for e in elements if e.get("layer") != "back" and e.get("type") in ("ad_widget", "collage_scene", "podcast_frame")]
        for c in (e for e in elements if e.get("type") == "lead"):
            c_h = max(34.0, float(c.get("size", chest_span)) * 0.72)
            for p in panels:
                if p["t_in"] < c["t_out"] and c["t_in"] < p["t_out"]:
                    p_h = float(p.get("h") or 220) * 0.56 + 12.0
                    if abs(c["y"] - p["y"]) < (c_h + p_h):
                        c["y"] = round(min(lim_y1 - c_h, p["y"] + p_h + c_h + 10))

    _fit_counts(elements, n_frames, fps)
    trans_choice = dir_cfg.get("transition") or profile.get("transition") or fmt.get("transition")
    transitions = []
    for k, ct in enumerate([] if trans_choice in ("none", "fade", "cut") else cuts or []):
        kind = TRANSITION_MIX[k % len(TRANSITION_MIX)] if trans_choice == "mix" else (trans_choice or "zoom_blur")
        transitions.append({"kind": kind, "t": round(ct, 3), "dur": TRANSITION_S.get(kind, 0.24)})
        peak_s = core.sfx_peak_s("whoosh")
        sfx.append({"kind": "whoosh", "t": round(max(0.0, ct - peak_s), 3)})
    flash = [{"t": 0.0, "dur": min(0.28, duration * 0.4)}] if opening else []

    plan: dict = {
        "fps": fps,
        "duration": round(duration, 4),
        "size": [w, h],
        "format": fmt_name,
        "camera": camera,
        "elements": elements,
        "sfx": sfx,
        "transitions": transitions,
        "flash": flash,
        "black": [],
        "qa": {"face_rows": list(person["face_rows"]), "safe": list(safe)},
    }
    if fmt.get("grade"):
        plan["grade"] = dict(fmt["grade"])
    if warnings:
        plan["warnings"] = warnings
    return plan


def repair(plan: dict, rec: dict) -> dict | None:
    g = rec.get("gates", {})
    w, h = plan["size"]
    req = (rec.get("text") or {}).get("required_px", core.min_text_px(w, h))
    p = copy.deepcopy(plan)
    caps = [e for e in p["elements"] if e["type"] == "lead"]
    kws = [e for e in p["elements"] if e["type"] == "word"]
    changed = False
    if g.get("inside_safe") == "FAIL":
        for c in caps:
            c["size"] = max(math.ceil(req), round(c["size"] * 0.88))
            c["y"] = round(c["y"] - 0.02 * h)
        for k in kws:
            k["size"] = max(math.ceil(req), round(k["size"] * 0.86))
            k["maxWidth"] = round(k["maxWidth"] * 0.9)
        for c in (e for e in p["elements"] if e["type"] == "combo"):
            for ln in c["lines"]:
                ln["size"] = max(math.ceil(req), round(ln["size"] * 0.88))
            c["maxWidth"] = round(c["maxWidth"] * 0.92)
        for w_el in (e for e in p["elements"] if e["type"] in ("ad_widget", "collage_scene", "podcast_frame")):
            if "w" in w_el:
                w_el["w"] = max(260, round(w_el["w"] * 0.9))
            if "h" in w_el:
                w_el["h"] = max(120, round(w_el["h"] * 0.9))
        for r_el in (e for e in p["elements"] if e["type"] in ("ring", "text3d", "ribbon3d", "orbit_cards")):
            if "radius" in r_el:
                r_el["radius"] = max(120, round(r_el["radius"] * 0.88))
        changed = True
    qa = rec.get("qa", {})
    if g.get("face_clear") == "FAIL" and (
        qa.get("face_covered_frames_over_2pct", 0)
        or qa.get("faces_covered_frames_over_2pct", 0)
        or not qa.get("faces_measured")
    ):
        for c in caps:
            c["y"] = round(c["y"] + 0.03 * h)
        for k in kws:
            k["y"] = round(k["y"] + 0.03 * h)
        changed = True
    if g.get("text_readable") == "FAIL":
        for c in caps:
            c["size"] = max(c["size"], math.ceil(req * 1.2))
        changed = True
    if g.get("sync_ok") == "FAIL":
        late = {r["id"]: r["word_t0"] for r in rec.get("sync", []) if not r["ok"]}
        for e in p["elements"]:
            if e["id"] in late:
                e["t_in"] = round(max(0.0, late[e["id"]] - 0.05), 3)
        changed = bool(late)
    return p if changed and p != plan else None
